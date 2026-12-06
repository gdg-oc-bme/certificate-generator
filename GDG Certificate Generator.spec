# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['GUI.py'],
    pathex=[],
    binaries=[],
    datas=[
    ('logo.png', '.'),
    (
        'template_certificate_no_line.jpg',
        '.',
    ),
    (
        'Open_Sans/static/OpenSans-Bold.ttf',
        'Open_Sans/static',
    ),
    (
        'Open_Sans/static/OpenSans-Regular.ttf',
        'Open_Sans/static',
    ),
    ('Open_Sans/OFL.txt','Open_Sans'),
],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='GDG Certificate Generator',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
