# RetroLink

Turns a small Debian computer into a file server for retro consoles, computers and emulators. You keep one copy of each game, and every device sees it under the folder names it expects.

> **Early version (0.1).** Try it on a spare machine or VM first.

## What it does

| Service | For | Based on |
|---|---|---|
| `samba` | MiSTer, emulators, PCs, PS2 with OPL | Samba |
| `udpfs` | PlayStation 2 with Neutrino or OPL (UDPFS/UDPBD) | [udpfsd](https://github.com/pcm720/udpfsd) |
| `ps3netsrv` | PlayStation 3 with webMAN MOD | [ps3netsrv](https://github.com/aldostools/webMAN-MOD) |
| `netatalk` | Vintage Macs over TCP/IP | Netatalk 4 |
| `etherdfs` | DOS PCs | [EtherDFS](https://etherdfs.sourceforge.net) |
| `ftp` | Consoles and old computers | vsftpd |
| `netiso` | Xbox 360 with the NetISO plugin | [netiso-srv](https://github.com/tuxuser/netiso-srv) |

Folder layouts: MiSTer, Batocera, Recalbox, RetroArch, EmuELEC, EmuDeck, RetroDECK, Analogue Pocket, PlayStation 2, PlayStation 3 and Xbox 360.

## Install

You need Debian 13 (trixie), or a 64-bit Raspberry Pi OS based on it.

```sh
sudo apt install git
git clone https://github.com/freemchr/retrolink.git
cd retrolink
sudo ./install.sh
```

Choose a web password when asked, then open `http://<address>:8480`. To keep games on another drive, use `sudo ./install.sh --storage /mnt/games/retrolink`.

To update, run `git pull` and `sudo ./install.sh` again. RetroLink never updates itself.

## Command line

Everything in the web app also works over SSH:

```sh
sudo retrolink status
sudo retrolink install samba legacy=yes
sudo retrolink password share
sudo retrolink layout on mister
sudo retrolink logs samba
sudo retrolink remove samba      # keeps your games
```

## Where games go

Put files in `roms/<maker>/<system>` inside the storage folder, for example `roms/nintendo/superfamicom`. The layouts are links to those folders. RetroLink never replaces or deletes your files.

## Security

Old devices need old, weak protocols, so use RetroLink on a home network you trust and never open its ports to the internet.

- SMB1 is off until you turn it on.
- The console servers have no passwords. They are read-only until you allow writing.
- The share password is separate from the web password, because old devices send it unprotected.
- The web app uses plain HTTP. Its web process has no special rights and passes requests to a small root service.
- Programs that Debian doesn't package are pinned to an exact version and checksum.

## Development

Python 3.13 from Debian, with no other libraries.

```sh
python3 -m unittest discover -s tests
```

A service is one small class in `retrolink/services/`: its packages, settings, config files and systemd units.

### Planned

- AppleTalk for older Macs, ADTPro for Apple II, and mTCP NetDrive for DOS
- Tests on real hardware
- Tagged releases

## Credits

RetroLink is new code inspired by [RetroNAS](https://github.com/retronas/retronas), and uses its folder-name data (see [NOTICE](NOTICE)). It isn't affiliated with RetroNAS. MIT licensed.
