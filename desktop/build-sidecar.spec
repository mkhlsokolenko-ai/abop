# PyInstaller spec: сборка Python-сайдкара в автономный бинарь ape-sidecar (onedir).
# Сборка из desktop/:  py -m PyInstaller --noconfirm build-sidecar.spec
# Итог: dist/ape-sidecar/  → кладётся в extraResources Electron (пользователю Python не нужен).
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []
# Пакеты, которые сайдкар импортирует ЛЕНИВО (внутри функций), PyInstaller сам не находит:
# статический анализ видит только импорты верхнего уровня. Поэтому их перечисляют здесь, и
# расхождение сторожит `tests/test_desktop_sidecar_build.py`. Так ушёл `pypdf`: PDF-вложение
# падало в СОБРАННОМ приложении (и на Windows, и на macOS) с «No module named pypdf», а docx и
# xlsx работали — они в списке были. Из исходников при этом всё работало, поэтому ошибка и дожила
# до пользователя.
for pkg in ("uvicorn", "fastapi", "starlette", "pydantic", "pydantic_core", "anyio",
            "pypdf", "docx", "openpyxl", "xlrd", "rapidocr_onnxruntime", "onnxruntime", "PIL",
            "certifi", "sidecar"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
# модули сайдкара — чтобы реестр нашёл их и в замороженной сборке
hiddenimports += collect_submodules("sidecar.modules")

# UI-фолбэк: копия ui/ внутрь сайдкара (первый офлайн-запуск, когда ABOP недоступен). В рантайме
# сайдкар предпочитает свежий UI с ABOP (/desktop-ui-bundle) — это лишь запасной вариант.
import os as _os
_ui = _os.path.join(_os.getcwd(), "ui")
if _os.path.isdir(_ui):
    for _root, _dirs, _fs in _os.walk(_ui):
        for _f in _fs:
            _abs = _os.path.join(_root, _f)
            _rel = _os.path.relpath(_root, _ui)
            datas.append((_abs, _os.path.join("ui_fallback", _rel) if _rel != "." else "ui_fallback"))

a = Analysis(
    ["run_sidecar.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True,
    name="ape-sidecar", console=False,  # окно консоли не всплывает; stdout идёт в пайп Electron
)
coll = COLLECT(exe, a.binaries, a.datas, name="ape-sidecar")
