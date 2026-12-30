# RetroLink

Turns a small Debian computer into a file server for retro consoles, computers and emulators. You keep one copy of each game, and every device sees it under the folder names it expects.

> **Early version (0.1).** Try it on a spare machine or VM first.

## What it does

| Service | For | Based on |
|---|---|---|
| `samba` | MiSTer, emulators, PCs, PS2 with OPL | Samba |
| `udpfs` | PlayStation 2 with Neutrino or OPL (UDPFS/UDPBD) | [udpfsd](https://github.com/pcm720/udpfsd) |
| `ps3netsrv` | PlayStation 3 with webMAN MOD | [ps3netsrv](https://github.com/aldostools/webMAN-MOD) |
| `netatalk` | Vintage Macs, over AppleTalk or TCP/IP | Netatalk 4 |
| `etherdfs` | DOS PCs | RetroLink's own server for the [EtherDFS](https://etherdfs.sourceforge.net) client |
| `ftp` | Consoles and old computers | vsftpd |
| `tnfs` | FujiNet (Atari 8-bit, C64, Apple II, ADAM) and ZX Spectrum | [tnfsd](https://github.com/FujiNetWIFI/tnfsd) |
| `webfiles` | Anything with an old web browser, read-only | RetroLink's own server |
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

Choose a user name and password for the web app when asked, then open `http://<address>:8480`. The **setup guide** opens by itself: tick the machines you own, choose one password for them, and RetroLink installs and sets up what they need. To keep games on another drive, use `sudo ./install.sh --storage /mnt/games/retrolink`.

To update, run `git pull` and `sudo ./install.sh` again. RetroLink never updates itself.

## Command line

The main functions also work over SSH:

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

## Shares

Under **Shares** you can share any folder, choose SMB or AFP for each one, and make it read-only or read/write. FTP always opens the whole storage folder, so it has one switch for all shares. Removing a share never deletes files.

## Discs, floppies and uploads

- **Discs & Floppies** opens CD and DVD images (`.iso`) and DOS or Atari ST floppy images (`.img`, `.ima`, `.st`). What is on them appears on the DOS drive and as a share of its own, which Windows 98 can map to a drive letter. It is a shared folder, not a CD drive, so copy protection and CD music don't work with it.
- **Files** uploads from a modern web browser. It never replaces a file.
- **Folder shortcuts**, under Shares, show a NAS folder inside another folder.

## Games on another NAS

Already have a collection on a Synology or other NAS? Under **Games on another NAS**, RetroLink finds the NAS, lists its shared folders and works out which folder belongs to which system. Nothing is copied, and the NAS is read-only unless you choose otherwise. Your devices see the games in a folder named after the NAS, such as `SNES/synology`.

While the NAS is off, opening a folder that uses it can take up to about 20 seconds and then fail.

## DOS PCs

Install `etherdfs`, then choose **Make a setup disk for a DOS PC**. Pick the network card and write the image to a floppy. On the PC, type `A:` and `CONNECT`, and drive F: appears.

## AppleTalk

RetroLink joins an existing AppleTalk network and never acts as a router. On a virtual machine you may need Debian's standard kernel (`linux-image-amd64`), as the cloud kernel has no AppleTalk.

## Security

Old devices need old, weak protocols, so use RetroLink on a home network you trust and never open its ports to the internet.

- SMB1 is off until you turn it on.
- The console servers have no passwords. They are read-only until you allow writing. The DOS drive has no password either, and can be changed unless you make it read-only.
- A NAS password is kept in a file only root can read.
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

- ADTPro for Apple II, and mTCP NetDrive for DOS
- Tests on real hardware
- Tagged releases

## Credits

RetroLink is new code inspired by [RetroNAS](https://github.com/retronas/retronas), and uses its folder-name data (see [NOTICE](NOTICE)). It isn't affiliated with RetroNAS. MIT licensed.
