"""A web proxy that makes today's web readable for old browsers.

It fetches pages over modern encryption and hands them on as plain, simple HTML over HTTP/1.0. Given a year, it shows
the web as the Internet Archive saved it then. It only serves the local network, and only fetches from the internet:
never from the local network, so an old browser can't be used to reach the router or other devices.
"""

import html
import http.client
import io
import ipaddress
import re
import socket
import ssl
import sys
import threading
import unicodedata
import urllib.parse
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
except ImportError:
    Image = None

BUSY = threading.BoundedSemaphore(24)
MAX_PAGE, MAX_FILE = 6_000_000, 700_000_000
WIDTH = 600         # images are made to fit an old screen
AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
ARCHIVE = "web.archive.org"
PLAIN = {}          # hosts that have no encryption

DROP = {"script", "style", "svg", "template", "video", "audio", "canvas", "object", "embed", "iframe", "math", "dialog"}
SKIP = {"link", "meta", "source", "track", "base", "noscript", "picture", "path", "wbr"}
BLOCK = {"article": "div", "section": "div", "header": "div", "footer": "div", "nav": "div", "main": "div",
         "aside": "div", "figure": "div", "figcaption": "p", "details": "div", "summary": "p", "search": "div",
         "strong": "b", "em": "i", "mark": "b", "time": "", "span": "", "button": "", "label": "", "picture": "",
         "del": "strike", "s": "strike", "ins": "u"}
KEEP = {"html", "head", "title", "body", "div", "p", "br", "hr", "a", "img", "b", "i", "u", "tt", "strike", "code", "pre",
        "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "table", "tr", "td", "th", "caption",
        "form", "input", "select", "option", "textarea", "blockquote", "center", "font", "sub", "sup", "small", "big",
        "address", "cite", "kbd", "samp", "var", "frameset", "frame", "noframes", "map", "area"}
ATTRIBUTES = {"href", "src", "alt", "name", "action", "method", "type", "value", "size", "rows", "cols", "colspan",
              "rowspan", "align", "valign", "bgcolor", "color", "text", "link", "vlink", "border", "checked", "selected",
              "maxlength", "start", "face", "cellpadding", "cellspacing", "usemap", "shape", "coords", "background"}
LETTERS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "--",
                         "\u2026": "...", "\u2022": "*", "\u20ac": "EUR", "\u2122": "(TM)", "\u2192": "->",
                         "\u2190": "<-", "\u200b": "", "\u2212": "-", "\u202f": " ", "\u2009": " ", "\ufeff": ""})


class Problem(Exception):
    pass


def latin(text):
    """Text in the one alphabet that every old browser has."""
    text = text.translate(LETTERS)
    try:
        return text.encode("latin-1")
    except UnicodeEncodeError:
        out = []
        for letter in text:
            if ord(letter) > 255:
                letter = unicodedata.normalize("NFKD", letter).encode("latin-1", "ignore").decode("latin-1") or "?"
            out.append(letter)
        return "".join(out).encode("latin-1", "replace")


def old_link(url):
    """Old browsers can't do https, so they ask for http and the proxy adds the encryption."""
    return "http://" + url[8:] if url[:8].lower() == "https://" else url


class Simple(HTMLParser):
    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.page, self.out, self.dropped = page, [], []

    def link(self, value):
        value = (value or "").strip()
        if value.lower().startswith("javascript:"):
            return ""
        try:
            return old_link(urllib.parse.urljoin(self.page, value)) if value[:1] != "#" else value
        except ValueError:
            return ""

    def handle_starttag(self, tag, attrs):
        if self.dropped:
            if tag == self.dropped[-1]:
                self.dropped.append(tag)
            return
        if tag in DROP:
            source = dict(attrs).get("src") if tag == "iframe" else None
            if source and self.link(source):
                self.out.append(f'<p><a href="{html.escape(self.link(source))}">[Frame]</a></p>')
            self.dropped.append(tag)
            return
        tag = BLOCK.get(tag, tag)
        if not tag or tag in SKIP or tag not in KEEP:
            return
        values = dict(attrs)
        if tag == "input" and (values.get("type") or "").lower() == "hidden":
            values = {key: values.get(key) for key in ("type", "name", "value")}
        if tag == "img":
            better = values.get("data-src") or values.get("data-original")
            if better and (not values.get("src") or values["src"].startswith("data:")):
                values["src"] = better
            if not values.get("src") and values.get("srcset"):
                values["src"] = values["srcset"].split()[0].rstrip(",")
            if not values.get("src") or values["src"].startswith("data:"):
                return
        parts = [tag]
        for name, value in values.items():
            if name not in ATTRIBUTES:
                continue
            if name in ("href", "src", "action", "background"):
                value = self.link(value)
            parts.append(name if value is None else f'{name}="{html.escape(value)}"')
        self.out.append("<" + " ".join(parts) + ">")

    def handle_startendtag(self, tag, attrs):
        if tag not in DROP:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.dropped:
            if tag == self.dropped[-1]:
                self.dropped.pop()
            return
        tag = BLOCK.get(tag, tag)
        if tag in KEEP and tag not in ("br", "img", "hr", "input", "frame", "area"):
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.dropped:
            self.out.append(html.escape(data, quote=False))


def simplify(text, page):
    parser = Simple(page)
    parser.feed(text)
    parser.close()
    return latin("".join(parser.out))


def unlock(data):
    """An old page is fine as it is, apart from links to encrypted sites."""
    return re.sub(rb'(?i)((?:href|src|action|background)\s*=\s*["\']?)https://', rb"\1http://", data)


def picture(data, kind):
    """A GIF or plain JPEG that fits an old screen, or None if it can't be read."""
    if Image is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as source:
            small = source.width <= WIDTH
            if source.format == "GIF" and small:
                return data, "image/gif"
            source.seek(0)
            image = source.convert("RGBA")
        if not small:
            image = image.resize((WIDTH, max(1, image.height * WIDTH // image.width)))
        back = Image.new("RGB", image.size, "white")
        back.paste(image, mask=image.getchannel("A"))
        out = io.BytesIO()
        if kind == "image/jpeg" or back.width * back.height > 40_000:
            back.save(out, "JPEG", quality=70, progressive=False)
            return out.getvalue(), "image/jpeg"
        back.quantize(128).save(out, "GIF")
        return out.getvalue(), "image/gif"
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None


def on_internet(address):
    address = ipaddress.ip_address(address)
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_global and not address.is_multicast


def connect(address, timeout=20, source_address=None):
    """Connect to a public address only. The address that was checked is the one that is used."""
    found = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    public = [item[4][:2] for item in found if on_internet(item[4][0].split("%")[0])]
    if not public:
        raise Problem("That address is on your own network. This proxy only opens the internet.")
    for number, target in enumerate(public[:3]):
        try:
            return socket.create_connection(target, timeout)
        except OSError:
            if number == min(len(public), 3) - 1:
                raise


def ask(method, url, headers, body, secure):
    parts = urllib.parse.urlsplit(url)
    try:
        host, port = parts.hostname, parts.port
    except ValueError:
        raise Problem("That address is not valid.") from None
    if not host:
        raise Problem("That address is not valid.")
    if secure:
        link = http.client.HTTPSConnection(host, port if port not in (None, 80) else 443, timeout=20,
                                           context=ssl.create_default_context())
    else:
        link = http.client.HTTPConnection(host, port or 80, timeout=20)
    link._create_connection = connect
    path = urllib.parse.quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._") + (
        "?" + urllib.parse.quote(parts.query, safe="/%:@!$&'()*+,;=~-._?[]") if parts.query else "")
    try:
        link.request(method, path, body=body, headers=headers)
        return link.getresponse()
    except BaseException:
        link.close()
        raise


def fetch(method, url, headers, body=None):
    """Follow redirects, prefer encryption, and return the answer with its final address."""
    for _ in range(8):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise Problem("Only web addresses work here.")
        secure = parts.scheme == "https" or (parts.port in (None, 80, 443) and not PLAIN.get(parts.hostname))
        try:
            answer = ask(method, url, headers, body, secure)
        except (OSError, http.client.HTTPException):
            if parts.scheme == "https" or not secure:
                raise
            if len(PLAIN) > 5000:
                PLAIN.clear()
            PLAIN[parts.hostname] = True
            answer = ask(method, url, headers, body, False)
        target = answer.getheader("Location")
        if answer.status not in (301, 302, 303, 307, 308) or not target:
            return answer, url
        answer.close()
        following = urllib.parse.urljoin(("https" if secure else "http") + url[url.index(":"):], target)
        before, after = parts.hostname, urllib.parse.urlsplit(following).hostname
        if before != after:
            headers = {key: value for key, value in headers.items() if key != "Cookie"}
        if answer.status in (301, 302, 303):
            method, body = ("HEAD" if method == "HEAD" else "GET"), None
        url = following
    raise Problem("That page keeps sending the browser in circles.")


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "RetroLink", "", 60

    def do_GET(self):
        self.answer()

    do_HEAD = do_POST = do_GET

    def do_CONNECT(self):
        self.page(501, "Use http", "Type the address with http:// instead of https://. The proxy adds the encryption.")

    def page(self, status, title, text):
        data = latin(f"<html><head><title>{html.escape(title)}</title></head><body><h1>{html.escape(title)}</h1>"
                     f"<p>{text}</p><hr><p><i>RetroLink web proxy</i></p></body></html>\n")
        self.reply(status, "text/html", data)

    def reply(self, status, kind, data, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def welcome(self):
        host = self.headers.get("Host", "").split(":")[0] or self.connection.getsockname()[0]
        year = self.server.year
        self.page(200, "RetroLink web proxy",
                  f"It works! Set this as the HTTP proxy in your browser:</p><p><b>{html.escape(host)}</b>, port "
                  f"<b>{self.server.server_port}</b></p><p>Then open any address that starts with http://. "
                  + (f"You will see the web as it was in {year}." if year else "You will see today's web, made simple."))

    def answer(self):
        if ipaddress.ip_address(self.client_address[0]).is_global:
            self.close_connection = True
            return
        if self.path.startswith("/"):
            self.welcome()
            return
        if not BUSY.acquire(timeout=30):
            self.page(503, "Busy", "Too many pages at once. Try again.")
            return
        try:
            self.relay()
        except Problem as exc:
            self.page(502, "Can't open this page", html.escape(str(exc)))
        except ssl.SSLError:
            self.page(502, "Can't open this page", "The site's encryption could not be trusted.")
        except socket.gaierror:
            self.page(502, "Can't open this page", "There is no site with that name.")
        except (ConnectionError, TimeoutError, OSError, http.client.HTTPException, ValueError):
            self.close_connection = True
            if not getattr(self, "started", False):
                self.page(502, "Can't open this page", "The site did not answer.")
        finally:
            BUSY.release()

    def relay(self):
        self.started = False
        url, year = self.path, self.server.year
        body, headers = None, {"User-Agent": AGENT, "Accept": "*/*", "Accept-Encoding": "identity",
                               "Accept-Language": self.headers.get("Accept-Language", "en")}
        if year:
            if self.command == "POST":
                raise Problem("Forms don't work on saved pages.")
            url = f"https://{ARCHIVE}/web/{year}0701id_/{url}"
        else:
            for name in ("Cookie", "Content-Type", "Range"):
                if self.headers.get(name):
                    headers[name] = self.headers[name]
            if self.command == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= 8_000_000:
                    raise Problem("That is too much to send.")
                body = self.rfile.read(length)
        answer, final = fetch(self.command, url, headers, body)
        with answer:
            status = answer.status
            if year and status == 404:
                raise Problem(f"The Internet Archive has no copy of this page from around {year}.")
            kind = (answer.getheader("Content-Type") or "application/octet-stream").split(";")[0].strip().lower()
            extra = [("Set-Cookie", re.sub(r"(?i);\s*(secure|httponly|samesite=[^;]*|partitioned)", "", value))
                     for value in (answer.msg.get_all("Set-Cookie") or []) if not year]
            if kind in ("text/html", "application/xhtml+xml") and self.command != "HEAD":
                data = answer.read(MAX_PAGE)
                if year:
                    self.reply(status, "text/html", unlock(data))
                    return
                found = re.search(rb'(?i)charset=["\']?([\w-]+)', data[:4000])
                charset = answer.msg.get_content_charset() or (found and found[1].decode()) or "utf-8"
                try:
                    text = data.decode(charset, "replace")
                except LookupError:
                    text = data.decode("utf-8", "replace")
                self.reply(status, "text/html", simplify(text, final), extra)
                return
            if kind.startswith("image/") and self.command != "HEAD":
                data = answer.read(MAX_PAGE * 4)
                made = picture(data, kind)
                if made or kind in ("image/gif", "image/jpeg"):
                    data, kind = made or (data, kind)
                self.reply(status, kind, data, extra)
                return
            self.started = True
            self.send_response(status)
            self.send_header("Content-Type", kind)
            for name in ("Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition"):
                if answer.getheader(name):
                    self.send_header(name, answer.getheader(name))
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            total = 0
            while self.command != "HEAD" and total < MAX_FILE and (chunk := answer.read(65536)):
                total += len(chunk)
                self.wfile.write(chunk)

    def log_message(self, text, *values):
        pass        # which pages are opened is nobody's business


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, year=""):
        self.year = year
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        pass        # old browsers often hang up early


def main():
    port, year = int(sys.argv[1]), sys.argv[2]
    Server.address_family = socket.AF_INET
    Server(("", port), year if year.isdigit() else "").serve_forever()


if __name__ == "__main__":
    main()
