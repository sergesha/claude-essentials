"""Build the immutable Linux image payload using the native preparation recipe."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

from knowledge_atlas import runtime
from knowledge_atlas.contracts import RuntimeConfig


def collect_cargo_materials(cargo: Path, materials: Path, build_log: Path):
    compiled = set()
    with build_log.open() as log:
        for line in log:
            if not line.startswith('{'):
                continue
            message = json.loads(line)
            if message.get('reason') != 'compiler-artifact':
                continue
            manifest = Path(message['manifest_path'])
            if manifest.is_relative_to(cargo):
                relative = manifest.relative_to(cargo)
                if relative.parts[:2] not in {('registry', 'src'), ('git', 'checkouts')}:
                    raise ValueError(f'unknown Cargo dependency source: {relative}')
                compiled.add(cargo.joinpath(*relative.parts[:4]))
    if not compiled:
        raise ValueError('no compiled dependency inventory in native build log')
    provenance = {}
    for source in sorted(compiled):
        relative = source.relative_to(cargo)
        inventory = {}
        for directory, folders, files in os.walk(source):
            folders[:] = [folder for folder in folders if folder not in {'.git', 'target'}]
            for name in files:
                if not name.lower().startswith(('license', 'licence', 'notice', 'copyright', 'copying', 'authors')):
                    continue
                path = Path(directory) / name
                if not path.is_file():
                    continue
                target = materials / 'cargo' / path.relative_to(cargo)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                inventory[str(path.relative_to(source))] = runtime._hash(target)
        if relative.parts[0] == 'git':
            revision = subprocess.check_output(['git', '-C', source, 'rev-parse', 'HEAD'], text=True).strip()
            identity = {'revision': revision}
        else:
            package = tomllib.loads((source / 'Cargo.toml').read_text())['package']
            if (package['name'], package['version']) == ('lance-tokenizer', '7.0.0'):
                notice = Path(__file__).parent / 'licenses/lance-tokenizer-7.0.0.NOTICE'
                target = materials / 'cargo' / relative / notice.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(notice, target)
                inventory[notice.name] = runtime._hash(target)
            archive = cargo / 'registry/cache' / relative.parts[-2] / (source.name + '.crate')
            license_id = package.get('license', '')
            identity = {'license': license_id, 'sha256': runtime._hash(archive),
                        'repository': package.get('repository')}
            if any(identifier in license_id for identifier in ('GPL', 'MPL', 'CDDL', 'EUPL', 'EPL')):
                sources = materials / 'corresponding-source'
                sources.mkdir(exist_ok=True)
                shutil.copy2(archive, sources / archive.name)
        provenance[str(relative)] = {**identity, 'notices': inventory}
    (materials / 'cargo-inventory.json').write_text(json.dumps(provenance, indent=2))


def record_native_outputs(root: Path, materials: Path):
    targets = {"poc9-extract": ("bin", "extract/target/debug/poc9-extract"),
               "terminusdb_dylib": ("cdylib", "terminusdb/src/rust/librust.so")}
    outputs, links = {}, []
    with (root / "prepare.log").open() as log:
        for line in log:
            if not line.startswith("{"):
                continue
            record = json.loads(line)
            if record.get("reason") == "build-script-executed" and record.get("linked_libs"):
                links.append({k: record[k] for k in ("package_id", "linked_libs")})
            if record.get("reason") != "compiler-artifact":
                continue
            name = record["target"]["name"]
            if name not in targets:
                continue
            kind, shipped = targets[name]
            if kind not in record["target"]["kind"]:
                continue
            digest = runtime._hash(root / shipped)
            matching = [f for f in record["filenames"] if runtime._hash(Path(f)) == digest]
            if not matching:
                raise ValueError(f"{name}: compiled artifact differs from installed output")
            outputs[shipped] = {"name": name, "kind": kind, "manifest": record["manifest_path"],
                                "filenames": matching, "sha256": digest}
    if len(outputs) != len(targets):
        raise ValueError("missing final Cargo compiler artifacts")
    material = materials / "cargo-inventory.json"
    receipt = {"outputs": outputs, "native_links": links, "inventory_sha256": runtime._hash(material),
               "recipe_sha256": runtime._hash(Path(__file__)),
               "compiled_count": len(json.loads(material.read_bytes()))}
    (materials / "cargo-outputs.json").write_text(json.dumps(receipt, indent=2))


def deduplicate_python_dependencies(application: Path, runtime_python: Path):
    """Share identical wheel files in the Docker layer, retaining both environments."""
    for application_site in application.glob('lib/python*/site-packages'):
        runtime_site = runtime_python / application_site.relative_to(application)
        for path in application_site.rglob('*'):
            peer = runtime_site / path.relative_to(application_site)
            if path.is_symlink() or peer.is_symlink() or not path.is_file() or not peer.is_file():
                continue
            left, right = path.stat(), peer.stat()
            if (left.st_mode, left.st_uid, left.st_gid, left.st_size) != (
                right.st_mode, right.st_uid, right.st_gid, right.st_size
            ):
                continue
            if not path.samefile(peer) and runtime._hash(path) == runtime._hash(peer):
                path.unlink()
                path.hardlink_to(peer)


def build():
    root = Path('/opt/atlas-seed')
    revision = os.environ['ATLAS_REVISION']
    targets = {"amd64": "linux-x86_64", "arm64": "linux-arm64"}
    target = os.environ.get("TARGETARCH")
    if (not re.fullmatch('[0-9a-f]{40}', revision)
            or target not in targets
            or os.environ.get("BUILDARCH") != target
            or runtime.platform_target() != targets[target]):
        raise SystemExit('the image build needs a full Git commit and a matching native Linux AMD64 or ARM64 builder')
    runtime._build_runtime(RuntimeConfig(root), image_revision=revision)

    # Retain the sources and legal materials associated with the shipped binaries.
    # Keep the build trees, Cargo caches and historical Git objects in the builder.
    materials = Path('/opt/atlas-distribution')
    materials.mkdir()
    shutil.copy2(root / 'downloads/swipl-10.0.2.tar.gz', materials)
    shutil.copy2(root / 'openwiki-prepare.log', materials / 'openwiki-prepare.log')
    cargo = root / 'cargo-home'
    collect_cargo_materials(cargo, materials, root / 'prepare.log')
    record_native_outputs(root, materials)
    lance, = cargo.glob('registry/src/*/lance-7.0.0')
    shutil.copytree(lance, materials / 'lance-7.0.0')
    # tus is loaded from its installed pack directory; Git metadata is not required there.
    shutil.rmtree(root / 'native-tools/swipl/lib/swipl/pack/tus/.git')
    extractor = root / 'extract/target/debug/poc9-extract'
    extractor.rename(root / 'poc9-extract')
    shutil.rmtree(root / 'extract/target')
    extractor.parent.mkdir(parents=True)
    (root / 'poc9-extract').rename(extractor)
    for name in ('downloads', 'sources', 'swipl-build', 'cargo-home', 'cargo-target'):
        shutil.rmtree(root / name)
    (root / 'prepare.log').unlink()
    deduplicate_python_dependencies(Path('/opt/knowledge-atlas/.venv'), root / 'python')


if __name__ == '__main__':
    build()
