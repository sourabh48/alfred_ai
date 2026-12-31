# Build from the repository root: python -m PyInstaller packaging/ALFRED.spec --noconfirm
import os
import shutil
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

root = Path(SPECPATH).parent
sys.path.insert(0,str(root))
from scripts.package_windows_release import source_identity, write_build_provenance
build_source = source_identity(root)
os.environ["ALFRED_LOCAL_RUNTIME"] = "true"
os.environ["ALFRED_AUTO_TRAIN_ON_STARTUP"] = "false"
os.environ["ALFRED_TASK_BACKEND"] = "huey"
os.environ["DJANGO_SETTINGS_MODULE"] = "alfred_ai.settings"
datas = [(str(root / "templates"), "templates"), (str(root / "static"), "static"),
         (str(root / "docs" / "guide"), "guide"), (str(root / "apps" / "ml_engine" / "data"), "apps/ml_engine/data"),  # the law file
         (str(root / "scripts" / "brain_finetune.py"), "scripts"),  # the nightly trainer runs in its own Python, as a file
         (str(root / "apps" / "ml_engine" / "services" / "persistent_memory.py"), "apps/ml_engine/services"),  # the search check compares its text
         (str(root / "apps" / "career" / "data"), "apps/career/data"),  # Career Ops company boards (CC BY 4.0)
         (str(root / "apps" / "mobility" / "services" / "travel" / "country_boxes.json"), "apps/mobility/services/travel")]  # offline maps
# Free keys go in only when the builder names their own private config (owner decision 2026-11-19); never committed.
if os.environ.get("ALFRED_BUNDLE_KEYS_FROM"):
    from alfred_ai import bundled_keys
    sealed = root / "build" / bundled_keys.FILE_NAME
    sealed.parent.mkdir(exist_ok=True)
    sealed.write_bytes(bundled_keys.seal(bundled_keys.read_env_file(Path(os.environ["ALFRED_BUNDLE_KEYS_FROM"]))))
    datas.append((str(sealed), "."))
binaries = []
# ALFRED Link (LINK2-001): the Go helper goes into _internal, where alfred_link.command() looks, when a Go toolchain is available at build time.
from scripts.build_alfred_link import build as build_alfred_link
if (link := build_alfred_link()) is not None:
    binaries.append((str(link), "."))
hiddenimports = ["alfred_launcher", "alfred_tray", "pystray._win32", "alfred_ai.native_settings", "diskcache.djangocache", "huey.contrib.djhuey",
                 "django.db.backends.sqlite3", "django.contrib.sessions.backends.db",
                 "django.template.backends.django", "django.contrib.auth.backends",
                 "corsheaders", "rest_framework", "rest_framework.authtoken",
                 # the nightly R2 backup (alfred_ai/services/auto_backup.py) runs these inside the app
                 "scripts.cloud_backup", "scripts.release_recovery", "scripts.release_gate", "scripts.verify_private_recovery"]
for package in ("corsheaders", "whitenoise", "rest_framework"):
    hiddenimports += collect_submodules(package, on_error="ignore")
for package in ("apps", "alfred_ai"):
    for file in (root / package).rglob("*.py"):
        if "__pycache__" in file.parts:
            continue
        relative = file.relative_to(root)
        module = ".".join(relative.with_suffix("").parts)
        hiddenimports.append(module.removesuffix(".__init__"))
        if "migrations" in relative.parts:
            datas.append((str(file), str(relative.parent)))
# These engines are imported dynamically or by the isolated OCR worker; sherpa_onnx is the "Hey ALFRED" spotter (L3-WAKE);
# pypdfium2 loads its engine from a file beside it.
for package in ("rapidocr_onnxruntime", "onnxruntime", "sherpa_onnx", "pypdfium2", "pypdfium2_raw"):
    package_data, package_binaries, package_imports = collect_all(package)
    datas += package_data
    binaries += package_binaries
    hiddenimports += package_imports
for package in ("huey", "diskcache", "waitress", "django", "djangorestframework", "pystray", "pypdfium2", "pypdf", "pdfplumber", "pdfminer.six"):
    datas += copy_metadata(package)
datas += collect_data_files("rest_framework")

analysis = Analysis(
    [str(root / "alfred_native.py")], pathex=[str(root)],
    binaries=binaries, datas=datas, hiddenimports=hiddenimports,
    hookspath=[str(root / "packaging" / "hooks")],
    excludes=["pytest", "IPython", "jupyter", "notebook", "selenium", "tensorboard", "piper"],  # piper: GPL-3.0, checkout-only
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="ALFRED",
          console=True, disable_windowed_traceback=False, upx=False,
          icon=str(root / "static" / "alfred.ico"))
launcher = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="ALFRED Launcher",
               console=False, disable_windowed_traceback=False, upx=False,
               icon=str(root / "static" / "alfred.ico"))
coll = COLLECT(exe, launcher, analysis.binaries, analysis.datas,
               strip=False, upx=False, name="ALFRED")
for name in ("Start ALFRED.cmd", "Stop ALFRED.cmd", "READ ME.txt"):
    shutil.copy2(root / "packaging" / "windows" / name, Path(coll.name) / name)
shutil.copy2(root / "NOTICE.txt", Path(coll.name) / "NOTICE.txt")
shutil.copy2(root / "packaging" / "project-identity.json", Path(coll.name) / "project-identity.json")
write_build_provenance(Path(coll.name),build_source,root)
