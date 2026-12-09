import sys
from pathlib import Path

# `almacen` (este módulo) y la raíz del repo (`fm.vda5050`, que usan los
# tests para comprobar que la order la acepta el FM).
AQUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(AQUI.parent.parent))
