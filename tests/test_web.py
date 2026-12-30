import re
import shutil
import subprocess
import unittest
from pathlib import Path

from retrolink import web

STATIC = Path(web.__file__).parent / "static"

# A page where everything exists and nothing happens, so that the scripts can load without a browser
PAGE = """{
const anything = () => new Proxy(function () {}, { get: (_, name) => name === Symbol.toPrimitive ? () => "" : name === "then" ? undefined
  : name === Symbol.iterator ? undefined : anything(), set: () => true, apply: () => anything(), construct: () => anything() });
const store = { getItem: () => null, setItem() {}, removeItem() {} };
Object.assign(globalThis, { document: anything(), window: globalThis, addEventListener() {}, localStorage: store, sessionStorage: store,
  matchMedia: () => ({ matches: false, addEventListener() {} }), location: { hash: "", port: "" }, innerWidth: 1000, scrollTo() {},
  setInterval: () => 0, setTimeout: () => 0, fetch: () => new Promise(() => {}), HTMLTableCellElement: class {}, Node: class {}, Event: class {} });
}
"""


class WebTests(unittest.TestCase):
    def test_every_file_of_the_page_is_served(self):
        page = (STATIC / "index.html").read_text()
        for path in re.findall(r'(?:src|href)="(/[^"]+)"', page):
            self.assertIn(path, web.PAGES)
        for name, _ in web.PAGES.values():
            self.assertTrue((STATIC / name).is_file(), name)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_scripts_load_together_and_draw_every_picture(self):
        scripts = re.findall(r'<script src="/([^"]+)"', (STATIC / "index.html").read_text())
        code = PAGE + "\n".join((STATIC / name).read_text().replace('"use strict";', "") for name in scripts)
        code += "\nfor (const name of PIXELS.names) pixels(name);\nfor (const name of Object.keys(LINES)) icon(name);\n"
        code += "for (const name of Object.keys(BADGES)) serviceIcon(name);\npicture('anything');\nprocess.exit(0);"
        done = subprocess.run(["node", "-"], input=code, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr[:900])
