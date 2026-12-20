"""Blueprint administrativo, organizado por dominio."""

from .common import admin_bp as admin_bp
from . import negocios as negocios
from . import agenda as agenda
from . import canchas as canchas
from . import clientes as clientes
from . import reportes as reportes
from . import caja as caja
