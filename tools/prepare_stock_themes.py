"""Build a Letter Smith stock theme pack from the verified portrait masters."""
import argparse
import json
from pathlib import Path
import tempfile

from PIL import Image


def build(archive, output):
    archive, output = archive.resolve(), output.resolve()
    catalog = json.loads((archive / 'stock-art-catalog.json').read_text(encoding='utf-8'))
    if [t['id'] for t in catalog['themes']] != [f'{i:03d}' for i in range(1, 101)]:
        raise ValueError('Expected all 100 numbered themes.')
    if output.exists():
        raise FileExistsError(output)
    category_source = Path(__file__).resolve().parents[1] / 'resources/stock/themes/categories.json'
    category_metadata = category_source.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    roles = ('cover', 'letter', 'wall', 'back')
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.stock-theme-build-') as temp:
        stage = Path(temp) / 'pack'
        stage.mkdir()
        themes = []
        for entry in catalog['themes']:
            identity = entry['id']
            folder = stage / identity
            folder.mkdir()
            paths = {}
            for role in roles:
                source = (archive / entry['assets'][role]).resolve()
                source.relative_to(archive)
                filename = f'{identity}/{role}.jpg'
                with Image.open(source) as im:
                    if im.size != (2048, 3072) or im.mode != 'RGB' or im.format != 'PNG':
                        raise ValueError(f'Unexpected artwork format: {source}')
                    icc = im.info.get('icc_profile')
                    if not icc:
                        raise ValueError(f'Missing source ICC profile: {source}')
                    im.save(stage / filename, 'JPEG', quality=92, subsampling=0,
                            optimize=True, icc_profile=icc)
                    im.thumbnail((144, 216), Image.Resampling.LANCZOS)
                    im.save(folder / f'{role}-preview.jpg', 'JPEG', quality=84, optimize=True)
                paths[role] = filename
            themes.append(dict(id=identity, name=entry['name'], assets=paths))
        (stage / 'catalog.json').write_text(
            json.dumps({'version': 1, 'themes': themes}, indent=2, ensure_ascii=False) + '\n',
            encoding='utf-8',
        )
        (stage / 'categories.json').write_bytes(category_metadata)
        stage.rename(output)
    return len(themes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(f'Packaged {build(args.archive, args.output)} themes.')
