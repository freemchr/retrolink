from .consoles import NetIso, Ps3NetSrv, UdpFs
from .computers import EtherDfs, Ftp, Netatalk, Tnfs, WebFiles
from .extras import AdtPro, Chat, Clock, Gopher, NetDrive, Nfs, OldWeb, PagePictures, Syncthing, Tftp
from .samba import Samba

SERVICES = {service.id: service for service in
            (Samba(), UdpFs(), Ps3NetSrv(), Netatalk(), EtherDfs(), Ftp(), NetIso(), Tnfs(), WebFiles(), OldWeb(), Clock(),
             Gopher(), Nfs(), Tftp(), PagePictures(), Chat(), NetDrive(), AdtPro(), Syncthing())}
