<p align="center"><img src="retrolink/static/logo.svg" alt="RetroLink" width="460"></p>

<p align="center"><strong>One home for all your retro games, for every old machine you own.</strong></p>

<p align="center">
<a href="https://github.com/freemchr/retrolink/actions/workflows/tests.yml"><img src="https://github.com/freemchr/retrolink/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
<a href="https://github.com/freemchr/retrolink/releases/latest"><img src="https://img.shields.io/github/v/release/freemchr/retrolink" alt="Latest release"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-05877f" alt="MIT licence"></a>
</p>

RetroLink turns a small Debian computer, virtual machine or Raspberry Pi into a file server for retro computers, consoles and emulators. You keep one copy of each game, and every machine gets it in the way it understands: a DOS PC sees drive F:, a classic Mac sees a volume in the Chooser, and a MiSTer sees its usual folders.

![The RetroLink overview page](docs/overview.png)

> [!NOTE]
> RetroLink is new and still growing. Every change is tested automatically and tried on a Debian 13 server, but most of the old machines it supports have not been tried with it yet. Keep a backup of your games, and please [say how it goes](https://github.com/freemchr/retrolink/issues) on yours.

## Install

You need a machine to spare with **Debian 13** (trixie), or a 64-bit Raspberry Pi OS based on it. Run this on it:

```sh
wget -qO- https://github.com/freemchr/retrolink/releases/latest/download/get.sh | sudo sh
```

1. Choose a user name and password for the web app when asked.
2. Open `http://<address of the machine>:8480` in a browser and sign in.
3. The **Setup Guide** opens. Tick the machines you own, choose one password for them, and RetroLink installs and sets up what they need.

![The Setup Guide](docs/setup.png)

**To update**, run the same command again. Your games and settings stay. The web app tells you when there is a new version, but RetroLink never updates itself. It asks GitHub for the newest version number once a day, which you can switch off in **Settings → Updates**.

<details>
<summary>Other ways to install</summary>

To read the code first, or to keep the games on another drive:

```sh
sudo apt install git
git clone https://github.com/freemchr/retrolink.git
cd retrolink
sudo ./install.sh --storage /mnt/games/retrolink
```

Leave out `--storage` to use `/srv/retrolink`. On a Debian without `sudo`, run the commands as root and leave `sudo` out.
</details>

## What it does

- **Set up in minutes.** Tick your machines and it does the rest. Untick one to uninstall what only it used. Every service, share and old protocol has an on/off switch.
- **Uses the NAS you have.** It finds your NAS, works out which folder belongs to which system, and shows the games to your old machines. Nothing is copied.
- **Discs and floppies over the network.** Mount an ISO or a floppy image in the browser and open it on DOS or Windows 98.
- **DOS made easy.** It makes a setup floppy with the driver for your network card. Type `CONNECT`, and drive F: appears.
- **Old computers back online.** Open today's websites on a 1990s browser, or see the web as it was in 1999.
- **Drag and drop.** Add games from any modern browser, unpack archives, and convert discs to CHD.
- **One copy of each game.** Folder layouts for MiSTer, Batocera, Recalbox, RetroArch, EmuELEC, EmuDeck, RetroDECK, Analogue Pocket, PlayStation 2, PlayStation 3 and Xbox 360 are links to the same files.
- **Sorts your games.** It recognises cartridge games by their contents, names them properly and puts them in the right folder.
- **Looks after your saves.** Keep them the same on every device with Syncthing, and back up a MiSTer every day.
- **See what is going on.** Connected devices, transfers, drives, network and logs on clear pages, with graphs of your top machines, daily usage and storage.
- **Looks the part.** Pixel art for every machine, a start-up screen like an old PC's, and a CRT mode with scanlines.

## What it supports

| Media and files | What you can do | Formats |
|---|---|---|
| **CDs and DVDs** | Open them in the browser, then use the files from DOS, Windows 98 and later | `.iso` |
| | Shrink them for emulators | `.iso`, `.cue`, `.gdi` to `.chd` |
| | Use them as a real CD-ROM drive on DOS, with NetDrive | `.iso` |
| | Start games from them on PS2, PS3 and Xbox 360 | `.iso` and what the console's loader accepts |
| **PC and Atari ST floppies** | Open them in the browser, then use the files on old computers | `.img`, `.ima`, `.vfd`, `.flp`, `.st` |
| | Use them as drive A: on DOS, over the network | `.img` |
| | Load them on an Atari ST with a SidecarTridge | `.st`, `.msa`, `.stx` |
| **Other floppies** | Load Atari 8-bit, C64, Apple II and CoCo disks with a FujiNet | what your FujiNet accepts |
| | Copy Apple II disks over Ethernet with ADTPro | what ADTPro accepts |
| **Hard disk images** | Use them as real drive letters on DOS, with NetDrive | `.dsk` |
| **Cartridge games** | Recognise, check, rename and sort them | Nintendo, Sega, Atari, NEC, SNK and others |
| | Load them on an Atari ST with a SidecarTridge | `.img`, `.rom`, `.stc`, `.bin` |
| **Archives** | Unpack them in the browser | `.zip`, `.7z`, `.rar`, `.lha`, `.lzh`, `.arj`, `.cab`, `.zoo`, `.tar`, `.tar.gz` |
| **Any other file** | Share it, upload it, and download it on old machines | all |

| Storage | How it connects |
|---|---|
| **The server's own disk** | Used from the start |
| **USB drives and extra disks** | ext4, ext3, ext2, XFS, Btrfs, F2FS, exFAT, FAT and NTFS. Empty disks can be prepared for you |
| **Your NAS** | SMB, any make, read-only unless you choose otherwise |

CD music and copy protection don't work over the network. RetroLink works with disc and disk images, so it doesn't read real discs or floppies.

### Services

| Service | For | Based on |
|---|---|---|
| `samba` | MiSTer, emulators, PCs, PS2 with OPL, and the original Xbox, GameCube, Wii and Amiga with homebrew or network software | Samba |
| `udpfs` | PlayStation 2 with Neutrino or OPL (UDPFS/UDPBD) | [udpfsd](https://github.com/pcm720/udpfsd) |
| `ps3netsrv` | PlayStation 3 with webMAN MOD | [ps3netsrv](https://github.com/aldostools/webMAN-MOD) |
| `netatalk` | Vintage Macs, over AppleTalk or TCP/IP | Netatalk 4 |
| `etherdfs` | DOS PCs | RetroLink's own server for the [EtherDFS](https://etherdfs.sourceforge.net) client |
| `ethflop` | DOS PCs: a floppy drive that uses disk images on the server | [ethflop](https://ethflop.sourceforge.net) |
| `ftp` | Consoles and old computers | vsftpd |
| `tnfs` | FujiNet (Atari 8-bit, C64, Apple II, ADAM, CoCo) and ZX Spectrum | [tnfsd](https://github.com/FujiNetWIFI/tnfsd) |
| `webfiles` | Anything with an old web browser, and the SidecarTridge for the Atari ST, read-only | RetroLink's own server |
| `netiso` | Xbox 360 with the NetISO plugin | [netiso-srv](https://github.com/tuxuser/netiso-srv) |
| `oldweb` | Old web browsers: opens today's sites, or the web as it was in a year from 1996 to 2012 | RetroLink's own proxy and the [Internet Archive](https://web.archive.org) |
| `wrp` | Very old web browsers: shows any site as a clickable picture | [WRP](https://github.com/tenox7/wrp) |
| `bbs` | Terminal programs and WiFi modems on a C64, Amiga, Atari or DOS PC: browse and download like on a BBS | RetroLink's own server and lrzsz |
| `dialup` | Old computers on a serial cable, and the Dreamcast on a USB modem | RetroLink's own modem and pppd |
| `chat` | The original AIM and ICQ programs | [Open OSCAR Server](https://github.com/mk6i/open-oscar-server) |
| `clock` | Setting the clock of old Macs and PCs | RetroLink's own server |
| `gopher` | Computers from before the web, read-only | RetroLink's own server |
| `netdrive` | DOS PCs with mTCP: disk images and CD-ROMs as real drives | [mTCP NetDrive](https://www.brutman.com/mTCP/) |
| `adtpro` | Apple II with an Ethernet card | [ADTPro](https://github.com/ADTPro/adtpro) |
| `nfs` | Linux handhelds, media players, Unix workstations | Linux NFS server |
| `syncthing` | Keeping saves the same on handhelds, phones, PCs and MiSTer | [Syncthing](https://syncthing.net) |
| `tftp` | Network boot and homebrew loaders, read-only | tftpd-hpa |

## Command line

Forgot the address of the web app? Log in to the server and type `retrolink url`. The main functions also work over SSH:

```sh
retrolink url                    # the address of the web app
sudo retrolink status
sudo retrolink install samba legacy=yes
sudo retrolink password share
sudo retrolink layout on mister
sudo retrolink logs samba
sudo retrolink games check       # compare games with the known good lists
sudo retrolink drives            # drives that can be added
sudo retrolink move games usb1   # keep the games on the drive "usb1"
sudo retrolink mister-backup     # back up every MiSTer now
sudo retrolink remove samba      # keeps your games
```

## Where games go

Put files in `roms/<maker>/<system>` inside the storage folder, for example `roms/nintendo/superfamicom`. The layouts are links to those folders. RetroLink never replaces or deletes your files.

### Keeping them on another drive

Add the drive under **Storage**, then open **Settings**, **Default Storage**, and choose where the games folder goes, and where everything else goes. RetroLink copies the files, compares every byte, and only then removes them from the old place. Sharing stops for about a minute at the end. The folders keep their names, so your devices need no changes. If the drive is unplugged, its folders are closed until it comes back.

The drive needs a Linux format such as ext4. RetroLink can prepare an empty one. A settings backup doesn't include this choice.

## A folder for each machine

In the **Setup Guide**, click **Change** in a machine's row to choose what it opens: one folder or several, on the server, an extra drive or a NAS. Several folders appear side by side, so a GameCube can see games from a USB drive and a NAS in one place. This works for Windows, Mac, DOS, original Xbox, GameCube, Wii and Amiga. The **Used By** column under **Shares** shows which machine opens what.

![The Shares page, showing which machine uses which share](docs/shares.png)

It is there to make things easy to find. A machine that signs in with your share password can still open the other shares.

## Overview graphs

- **Top Machines** ranks your machines by how much data they moved in the last 7 days, 30 days or year.
- **Daily Usage** has a square for each day, brighter the more data moved. Point at a square, or tap it, to see the amount and which machines were on.
- **Storage Gauge** shows how full the server, your NAS and extra drives are.

RetroLink counts file sharing over TCP, and DOS PCs on EtherDFS. It can't count Macs on AppleTalk or consoles on UDPFS, and it can miss the last seconds of a transfer, so the totals are close estimates. They stay on your server for about a year.

## Looks

Every machine has its own pixel art, drawn for RetroLink. Its screen and lights are on while the machine is connected.

When you open RetroLink, a **start-up screen** counts the memory and checks your real drives, NAS and services, like an old PC. Any key skips it, and you can switch it off under **Appearance**.

![The start-up screen](docs/startup.webp)

**CRT Mode**, in the top right corner, adds scanlines, a soft glow and the rounded corners of an old monitor. It doesn't flicker.

![CRT mode, with a pixel art machine for each device](docs/crt.webp)

## Recognising your devices

Devices appear under **Devices** when they connect. Computers that open a Windows share also show their name and system, such as Windows 98, XP or 11. DOS PCs and Macs are recognised by how they connect. For anything else you can choose a name and picture yourself, and RetroLink keeps your choice.

## Who can sign in

Under **Settings → Users & Access** you can add as many sign-ins as you like, and see when each password was last changed.

![Users & Access, with the date each password was changed](docs/users.png)

- **Share sign-ins** are for your devices. Each one can change files, or only read them. They work for Windows, Mac and FTP. Services without a password, such as the DOS network drive, stay open to everyone on your network.
- **Web app sign-ins** are for RetroLink itself. Everyone there can change everything.

On the command line, use `retrolink users`, `retrolink user-add` and `retrolink user-remove`. A backup holds the names, but never the passwords.

## Shares

Under **Shares** you can share any folder, choose SMB or AFP for each one, and make it read-only or read/write. FTP always opens the whole storage folder, so it has one switch for all shares. Removing a share never deletes files.

## Discs, floppies and uploads

![The Discs & Floppies page](docs/discs.png)

- **Discs & Floppies** opens CD and DVD images (`.iso`) and DOS or Atari ST floppy images (`.img`, `.ima`, `.st`). What is on them appears on the DOS drive and as a share of its own, which Windows 98 can map to a drive letter. It is a shared folder, not a CD drive, so copy protection and CD music don't work with it.
- **Files** shows all your folders. Choose one, and upload to it from a modern web browser. It never replaces a file.
- **Folder Shortcuts**, under Shares, show a NAS folder inside another folder.

## Sorting and checking games

![Sorting and checking games on the Files page](docs/files.png)

Put cartridge games in the `import` folder, then choose **Sort the Import Folder** on the Files page. RetroLink
recognises each game by its contents, gives it its proper name and moves it to its system. **Check My Games** compares
the games you already have with the same lists. Nothing is ever deleted or replaced. The checksum lists come from the
[Hardware Target Game Database](https://github.com/frederic-mahe/Hardware-Target-Game-Database) and are downloaded the
first time you use them. Or type `sudo retrolink games check`, `rename` or `import`.

## Extra drives

![The Storage page, showing what is connected and how](docs/storage.png)

The Storage page shows every NAS and drive in use and how it is connected. Plug in a USB drive or add a disk and choose
**Add a Drive**: it becomes a folder that you can share. RetroLink never formats a
disk that has partitions, a filesystem or any data it can find. It reads the whole disk first, or on disks over 64 GB the
first 4 GB, the end and samples in between.

## Save sync

Install `syncthing`, or tick **Save Sync** in the Setup Guide. On the other device, install [Syncthing](https://syncthing.net/downloads/), add RetroLink with the QR code or the ID on its page, then click **Approve** in RetroLink and accept the folders on the device. Changed and deleted saves are kept for 30 days.

It only works on your home network unless you turn on **Also sync away from home**. Close a game before you play it on another device, or both saves are kept and one is renamed.

## MiSTer backups

On the Devices page, type in the address of your MiSTer. RetroLink copies its saves, save states and settings to
`backups/mister` once a day while the MiSTer is on, and keeps the last 30 versions that differ. It only reads from the
MiSTer, and leaves out scripts and Wi-Fi settings because those can hold passwords.

## Games on another NAS

Already have a collection on a NAS? Under **Storage**, RetroLink finds the NAS, lists its shared folders and works out which folder belongs to which system. Nothing is copied, and the NAS is read-only unless you choose otherwise. Your devices see the games in a folder named after the NAS, such as `SNES/nas`.

While the NAS is off, opening a folder that uses it can take up to about 20 seconds and then fail.

## DOS PCs

Install `etherdfs`, then choose **Make a Setup Disk for a DOS PC**. Pick the network card and write the image to a floppy. On the PC, type `A:` and `CONNECT`, and drive F: appears.

For a floppy drive over the network, also install `ethflop` and make a new setup disk. After `CONNECT` and `INSTALL`, type `C:\RETROLNK\FLOPPY GAME` to put the image `game.img` from the `floppies` folder in drive A:.

## BBS and dial-up

Install `bbs`, then dial `ATDT<address of RetroLink>:23` from a WiFi modem, or use any telnet program. It looks like a board from the 1990s: an ANSI logo, a handle prompt, last callers and framed menus. DOS and Amiga terminals get the old block graphics, a C64 gets its own colours, and plain text for 80 or 40 columns works everywhere. The handle is only for fun, there is no password. It sends files with ZMODEM, YMODEM or XMODEM. Uploads are off until you allow them. A `welcome.txt` in the `bbs` folder greets your callers.

![Logging in to the BBS](docs/bbs.png)

Install `dialup` for machines without a network. With a USB serial adapter and a null modem cable, RetroLink acts as a Hayes modem: `ATDTbbs.example.com:6400` calls a BBS, `ATDTRETROLINK` calls its own, and any phone number starts an internet connection (PPP). With a USB modem that can do voice, it answers a Dreamcast. The Dreamcast side has only been tested with a simulated modem so far.

## AppleTalk

RetroLink joins an existing AppleTalk network and never acts as a router. On a virtual machine you may need Debian's standard kernel (`linux-image-amd64`), as the cloud kernel has no AppleTalk.

## Backing up your settings

**Settings → Backup & Restore** saves your services, settings, shares, folders for each machine, drives, MiSTers and device names to a file. It holds no games, saves or passwords. After a restore, set the share password and connect any NAS again. Extra drives are recognised when they are plugged in, and are never formatted.

## Security

Old devices need old, weak protocols, so use RetroLink on a home network you trust and never open its ports to the internet.

- SMB1 is off until you turn it on.
- The console servers have no passwords. They are read-only until you allow writing. The DOS drive has no password either, and can be changed unless you make it read-only. Nor do the network floppies, which can always be changed.
- Web Downloads, Gopher, TNFS and the BBS have no password and let anyone on your network read the whole storage folder, including MiSTer backups. Leave them off if you don't need them.
- NAS and MiSTer passwords are kept in files only root can read.
- The share password is separate from the web password, because old devices send it unprotected.
- The web proxy only serves your own network, and refuses to open addresses inside it. Don't sign in to anything that matters through it or WRP.
- The web app uses plain HTTP. Its web process has no special rights and passes requests to a small root service.
- Programs that Debian doesn't package are pinned to an exact version and checksum.

## Development

Python 3.13 from Debian, with no other libraries.

```sh
python3 -m unittest discover -s tests
```

A service is one small class in `retrolink/services/`: its packages, settings, config files and systemd units.

### Planned

- Tests on real hardware

## Help and ideas

Found a fault, or got it working on a real machine? Please [open an issue](https://github.com/freemchr/retrolink/issues). Say which machine and software you used, and attach the log from the **Logs** page after removing anything private.

## Credits

RetroLink is new code inspired by [RetroNAS](https://github.com/retronas/retronas), and uses its folder-name data (see [NOTICE](NOTICE)). It isn't affiliated with RetroNAS. The pixel art was drawn for RetroLink. The code is [MIT licensed](LICENSE).

RetroLink comes with no games. Only use copies you are allowed to have.
