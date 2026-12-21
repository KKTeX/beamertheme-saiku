"""Use distinct basenames in the upload, including links and build examples."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
examples = [*root.joinpath('examples').iterdir(), root / 'ivory-mv.tex']
docs = list(root.joinpath('viewer').glob('*.md'))
names = {p.stem: 'saiku-' + p.stem for p in examples if p.suffix == '.tex'}
pattern = re.compile(r'(?<![\w-])(' + '|'.join(map(re.escape, sorted(names, key=len, reverse=True))) + r')(?![\w-])')
for path in root.rglob('*'):
    if path.suffix not in {'.tex', '.md', '.mjs', '.py', '.html'}:
        continue
    text = pattern.sub(lambda m: names[m[0]], path.read_text().replace('crystal.obj', 'saiku-crystal.obj'))
    for doc in docs:
        if doc.name == 'README.md':
            text = text.replace('viewer/README.md', 'viewer/saiku-viewer-README.md')
            if path.parent == doc.parent:
                text = text.replace('(README.md)', '(saiku-viewer-README.md)')
        else:
            text = text.replace(doc.name, 'saiku-' + doc.name)
    text = text.replace('images/saiku-first-motion.gif', 'images/first-motion.gif')
    text = text.replace('](../tools/pptx-native/', '](https://github.com/KKTeX/beamertheme-saiku/blob/main/tools/pptx-native/')
    path.write_text(text)
for path in examples + docs:
    prefix = 'saiku-viewer-' if path.name == 'README.md' else 'saiku-'
    path.rename(path.with_name(prefix + path.name))
