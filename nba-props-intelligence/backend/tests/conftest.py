import os
import tempfile

# Base de datos temporal aislada para las pruebas (antes de importar la app)
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["RAW_CACHE_DIR"] = f"{_tmp}/raw"
os.environ.setdefault("N_SIMS", "20000")
