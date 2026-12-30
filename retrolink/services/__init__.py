from .consoles import NetIso, Ps3NetSrv, UdpFs
from .computers import EtherDfs, Ftp, Netatalk, Tnfs, WebFiles
from .samba import Samba

SERVICES = {service.id: service for service in
            (Samba(), UdpFs(), Ps3NetSrv(), Netatalk(), EtherDfs(), Ftp(), NetIso(), Tnfs(), WebFiles())}
