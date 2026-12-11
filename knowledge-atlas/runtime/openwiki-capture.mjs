// Version-bound raw-only entry point. No public ingest orchestration / Personal Wiki.
import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [dist, kind] = process.argv.slice(2);
const root = process.env.OPENWIKI_CONFIG_DIR;
const spec = JSON.parse(await fs.readFile(path.join(root, 'capture-input.json'), 'utf8'));
const { createConnectorRegistry } = await import(pathToFileURL(path.join(dist, 'connectors/registry.js')));
const connector = createConnectorRegistry()[kind];
if (!['git-repo', 'custom-mcp'].includes(kind) || !connector) throw new Error('unsupported capture route');
let result;
if (kind === 'git-repo') {
  const dir = path.join(root, 'connectors', kind);
  await fs.mkdir(dir, { recursive: true, mode: 0o700 });
  await fs.writeFile(path.join(dir, 'config.json'), JSON.stringify({ repos: [spec.repo] }), { mode: 0o600 });
  if (spec.previousCheckpoint) {
    await fs.writeFile(path.join(dir, 'state.json'), JSON.stringify({ version:1, latestIds:{ [spec.repo.id]:spec.previousCheckpoint } }), { mode:0o600 });
  }
  result = await connector.ingest();
} else {
  result = await connector.ingest({ connectorConfig: spec.connectorConfig });
}
if (result.status !== 'success' || result.warnings.length || result.rawFiles.length !== 1)
  throw new Error('native capture did not complete a raw acquisition');
const raw = path.resolve(result.rawFiles[0]);
if (!raw.startsWith(path.join(root,'connectors',kind,'raw') + path.sep))
  throw new Error('native output escaped isolated workspace');
const wiki = await fs.readdir(path.join(root,'wiki'), {recursive:true}).catch(() => []);
if (wiki.some(p => p.endsWith('.md'))) throw new Error('capture unexpectedly authored a Wiki');
await fs.writeFile(path.join(root,'capture-result.json'), await fs.readFile(raw), {mode:0o600});
