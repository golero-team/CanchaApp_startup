"""Blueprint administrativo, organizado por dominio."""

from . import agenda as agenda
from . import caja as caja
from . import canchas as canchas
from . import clientes as clientes
from . import negocios as negocios
from . import personal as personal
from . import reportes as reportes
from . import tienda as tienda
from .common import admin_bp as admin_bp
