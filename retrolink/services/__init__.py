from .consoles import NetIso, Ps3NetSrv, UdpFs
from .computers import EtherDfs, EthFlop, Ftp, Netatalk, Tnfs, WebFiles
from .extras import AdtPro, Bbs, Chat, Clock, DialUp, Gopher, NetDrive, Nfs, OldWeb, PagePictures, Syncthing, Tftp
from .samba import Samba

SERVICES = {service.id: service for service in
            (Samba(), UdpFs(), Ps3NetSrv(), Netatalk(), EtherDfs(), EthFlop(), Ftp(), NetIso(), Tnfs(), WebFiles(), OldWeb(), Clock(),
             Gopher(), Nfs(), Tftp(), PagePictures(), Chat(), NetDrive(), AdtPro(), Syncthing(), DialUp(), Bbs())}
