// Validate current exact sidecars against the pinned native resolver.
import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {pathToFileURL} from 'node:url';
const [dist, sourceRoot] = process.argv.slice(2);
const {RepositoryEvidenceResolver} = await import(pathToFileURL(path.resolve(dist,'claims/evidence/repository/resolver.js')));
const {parseRepositoryEvidenceResource} = await import(pathToFileURL(path.resolve(dist,'claims/evidence/repository/resource.js')));
const {readRepositoryPageManifest} = await import(pathToFileURL(path.resolve(dist,'generation/page-manifest.js')));
const {ClaimsStore} = await import(pathToFileURL(path.resolve(dist,'claims/brains/code/store.js')));
const claimsStore = new ClaimsStore(sourceRoot);
const resolver = new RepositoryEvidenceResolver({rootDir:sourceRoot});
const wiki=path.join(sourceRoot,'openwiki');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function walk(dir) {
  const entries=await fs.readdir(dir,{withFileTypes:true});
  const result=[];
  for(const e of entries){
    const p=path.join(dir,e.name);
    if(e.isDirectory())result.push(...await walk(p));
    else if(e.isFile())result.push(p);
    else throw new Error('unexpected file type in native Wiki');
  }
  return result;
}
const files=await walk(wiki);
const manifest=await readRepositoryPageManifest(sourceRoot);
const expected=Object.keys(manifest.pages).sort();
if(JSON.stringify((await claimsStore.discoverPages()).sort())!==JSON.stringify(expected)
 || JSON.stringify((await claimsStore.discoverSidecarPages()).sort())!==JSON.stringify(expected))
  throw new Error('native page, sidecar and manifest inventories differ');
const results=[];
for (const [page, rec] of Object.entries(manifest.pages)) {
  const rel=page.replace(/^\/openwiki\//,'');
  const sidePath=path.join(wiki,'.claims',rel.replace(/\.md$/,'.json'));
  const pagePath=path.join(wiki,rel);
  const pb=await fs.readFile(pagePath), sb=await fs.readFile(sidePath);
  const pageVersion='sha256:'+sha(pb);
  const side=await claimsStore.loadPage(page);
  if(side.schemaVersion!==1 || side.pageVersion!==pageVersion || rec.pageVersion!==pageVersion)
    throw new Error('page/sidecar/manifest version mismatch: '+page);
  const claims=[];
  for(const claim of side.claims){
    const evidence=[];
    for(const original of claim.evidence){
      const value=await resolver.resolve(original.resource,original.version);
      if(!value || value.evidence.version!==original.version || value.evidence.resource!==original.resource)
        throw new Error('stale or unresolved Claim: '+claim.id);
      const parsed=parseRepositoryEvidenceResource(value.evidence.resource);
      evidence.push({original,resolved:value,parsed});
    }
    if(!evidence.length) throw new Error('Claim has no evidence');
    claims.push({claim,evidence});
  }
  results.push({page:rel,pageVersion,sidecarSha256:sha(sb),claims});
}
const sidecars=files.filter(p=>p.startsWith(path.join(wiki,'.claims')+path.sep));
if(sidecars.length!==results.length) throw new Error('unexpected native sidecar inventory');
console.log(JSON.stringify({pages:results}));
