from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops, PdfParser

from officialProfile import official_manifest, official_profile, snapshot_assets, OfficialRenderError
from officialRenderer import compose_certificate, encode_certificate
from reservationIntent import asset_manifest, render_profile, verify_assets
from test_registry_client import TIME


def item(name='Synthetic Recipient', code='GDG-2026-0000'):
    return dict(name=name, code=code, display_title='Synthetic Workshop', display_date='2026-11-28', issued_at=TIME)


def pdf_image(path):
    with PdfParser.PdfParser(filename=str(path)) as pdf:
        assert len(pdf.pages)==1
        page=pdf.read_indirect(pdf.pages[0])
        encoded=pdf.read_indirect(page[b'Resources'][b'XObject'][b'image'])
        with Image.open(BytesIO(encoded.buf)) as embedded:
            return page[b'MediaBox'], embedded.convert('RGB')


def test_explicit_official_profile_and_legacy_compatibility():
    legacy=asset_manifest('template_certificate_no_line.jpg')
    assert render_profile(legacy).startswith('gdg-assets-v1-')
    verify_assets(legacy)
    with pytest.raises(OfficialRenderError): snapshot_assets(legacy)
    assets=official_manifest('template_certificate_no_line.jpg')
    assert assets==official_manifest('template_certificate_no_line.jpg')
    assert official_profile(assets).startswith('gdg-official-v2-')
    assert render_profile(assets)==official_profile(assets)
    verify_assets(assets)


@pytest.mark.parametrize('name',['Alex Johnson','أحمد محمد','محمد أحمد Alexander Johnson',
    'أحمد محمد عبد الرحمن صالح محمود','Christopher Jonathan Montgomery Alexander Johnson'])
def test_real_jpg_pdf_code_visibility_dimensions_and_bounds(tmp_path,name):
    frozen=snapshot_assets(official_manifest('template_certificate_no_line.jpg'))
    image=compose_certificate(item(name),frozen)
    other=compose_certificate(item(name,'GDG-2026-9999'),frozen)
    difference=ImageChops.difference(image,other).getbbox()
    assert difference is not None
    width,height=image.size
    left,top,right,bottom=difference
    assert left>=90*width/2048 and right<=1080*width/2048
    assert top>=1370*height/1447 and bottom<=1435*height/1447
    jpg=tmp_path/'GDG-2026-0000.jpg'; pdf=tmp_path/'GDG-2026-0000.pdf'
    jpg.write_bytes(encode_certificate(image,'jpg'))
    pdf.write_bytes(encode_certificate(image,'pdf'))
    with Image.open(jpg) as output:
        assert output.size==image.size and output.format=='JPEG'
        # Actual encoded pixels differ from the underlying template in the ID box.
        box=(round(90*width/2048),round(1370*height/1447),round(1080*width/2048),round(1435*height/1447))
        assert ImageChops.difference(output.convert('RGB').crop(box), frozen.template().crop(box)).getbbox()
    media,embedded=pdf_image(pdf)
    assert embedded.size==(3508,2480)
    assert media==pytest.approx([0,0,3508/300*72,2480/300*72],abs=0.1)
    # The PDF embeds actual code-bearing pixels, not metadata-only text.
    assert ImageChops.difference(embedded.crop(box), frozen.template().crop(box)).getbbox()


def test_verified_memory_assets_are_used_after_paths_change(monkeypatch):
    frozen=snapshot_assets(official_manifest('template_certificate_no_line.jpg'))
    def forbidden(*args,**kwargs): raise OSError('asset path replaced')
    monkeypatch.setattr(Path,'open',forbidden)
    assert compose_certificate(item(),frozen).size==(3508,2480)


@pytest.mark.parametrize('alter',[lambda a:a['baseline']['files']['template'].update(sha256='0'*64),
    lambda a:a['contract'].update(font_size=90),lambda a:a['official']['officialRenderer'].update(sha256='0'*64)])
def test_modified_or_substituted_profile_rejected(alter):
    assets=official_manifest('template_certificate_no_line.jpg'); alter(assets)
    with pytest.raises(OfficialRenderError): snapshot_assets(assets)


@pytest.mark.parametrize('code',['../escape','GDG-2026-0000.pdf','gdg-2026-0000','GDG-2026-0000/other'])
def test_invalid_code_never_drawn(code):
    frozen=snapshot_assets(official_manifest('template_certificate_no_line.jpg'))
    with pytest.raises(OfficialRenderError): compose_certificate(item(code=code),frozen)


def test_exact_footer_glyphs_are_present_and_pdf_pixels_depend_on_code(tmp_path):
    from PIL import ImageDraw
    frozen=snapshot_assets(official_manifest('template_certificate_no_line.jpg'))
    image=compose_certificate(item(code='GDG-2026-1234'),frozen)
    expected=frozen.template(); draw=ImageDraw.Draw(expected)
    sx,sy=expected.width/2048,expected.height/1447
    font=frozen.baseline['_load_font'](frozen.baseline['regular_font_path'],round(24*(sx+sy)/2))
    draw.text((round(115*sx),round(1385*sy)),'Certificate ID: GDG-2026-1234',font=font,fill=(60,64,67))
    box=tuple(round(v*s) for v,s in zip((90,1370,1080,1435),(sx,sy,sx,sy)))
    assert ImageChops.difference(image.crop(box),expected.crop(box)).getbbox() is None
    other=compose_certificate(item(code='GDG-2026-9876'),frozen)
    for format in ('jpg','pdf'):
        first=tmp_path/('first.'+format); second=tmp_path/('second.'+format)
        first.write_bytes(encode_certificate(image,format));second.write_bytes(encode_certificate(other,format))
        if format=='pdf':
            a=pdf_image(first)[1];b=pdf_image(second)[1]
        else:
            with Image.open(first) as src:a=src.convert('RGB')
            with Image.open(second) as src:b=src.convert('RGB')
        bounds=ImageChops.difference(a,b).getbbox()
        assert bounds is not None and bounds[1]>=box[1] and bounds[3]<=box[3]
