"""Connect native compilation/extraction to a candidate; publication stays separate."""
import copy
import hashlib
import json
import time
import threading
from pathlib import Path
from .wiki_stage import WikiStage, validate_source_records
from .extract_stage import combine_pages, extract_wiki, validate_mandatory_extraction
from .relations import resolve_relations
from .git_store import git
from .publication import Publications, commit_files
from .feedback import compilation_impact

async def ingest(store, evidence, sources, *, recorded_at, model, agent=None,
                 previous_commit=None, resume_wiki=None, resume_extraction=None, resume_workspace=None,
                 extract_workers=2, model_profile=None, relation_model_profile=None, remove_sources=(),
                 source_set=None, source_records=None, openwiki_root=None, wiki_model_profile=None, correction_instructions=None,
                 ontology_language="en"):
    evidence=Path(evidence);evidence.mkdir(parents=True,exist_ok=False)
    execution={'status':'running','recorded_at':recorded_at,'previous_commit':previous_commit,
               'sources':copy.deepcopy(sources),'remove_sources':list(remove_sources),'resumed':{'wiki':resume_wiki is not None,'extraction':resume_extraction is not None,'workspace':str(resume_workspace) if resume_workspace else None},'stages':{}}
    started=time.monotonic();calls=[];call_lock=threading.Lock()
    def save(name,value):
        data = (json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode()
        (evidence/(name+'.json')).write_bytes(data)
        if name.startswith('extraction-page-'):
            execution.setdefault('page_hashes', {})[name+'.json'] = hashlib.sha256(data).hexdigest()
    def tracked(request):
        trace={'request':copy.deepcopy(request)};begin=time.monotonic()
        if hasattr(model,'prepare_request'):
            trace['effective_request']=model.prepare_request(request)
            trace['model_profile']=model.effective_profile(request['operation'])
        with call_lock:
            calls.append(trace);save('model-calls',calls)
        try:
            response=model(request)
            with call_lock:trace['response']=copy.deepcopy(response)
            return response
        except Exception as exc:
            with call_lock:trace['error']=str(exc)
            raise
        finally:
            with call_lock:
                trace['elapsed_seconds']=time.monotonic()-begin;save('model-calls',calls)
    tracked.recovery = getattr(model, 'recovery', None)
    save('model-calls',calls)
    retained_pages = []
    try:
        previous=store.read(previous_commit) if previous_commit else None
        if resume_extraction is not None:
            validate_mandatory_extraction(resume_extraction)
        binding=None;metadata=None
        if previous:
            pubs=Publications(store);ready=pubs.ready();manifest=previous['manifest']
            origin=manifest.get('proposal_base_content',previous_commit)
            base_publication=manifest.get('proposal_base_publication')
            if ready:
                published=pubs.read(ready)['content_commit']
                if previous_commit==published:
                    origin=published;base_publication=ready
                elif (manifest['status']!='candidate' or base_publication!=ready or origin!=published):
                    raise ValueError('stale native update: select current published content or its proposal')
                git(store.root,'merge-base','--is-ancestor',origin,previous_commit)
            elif base_publication is not None:
                raise ValueError('stale native update: proposal publication is not current READY')
            binding={'proposal_base_content':origin,'proposal_base_publication':base_publication}
            files=git(store.root,'ls-tree','--name-only',previous_commit).splitlines()
            if manifest['status']=='candidate' and 'proposal.json' in files:
                metadata=json.loads(git(store.root,'show',previous_commit+':proposal.json'))
            else:
                metadata={'base_content':previous_commit,'base_publication':base_publication,
                          'method':'Native Wiki/Utopia update','recorded_at':recorded_at}
        begin=time.monotonic()
        if source_set is not None:
            from .openwiki_stage import OpenWikiStage, planning_only, validate_withdrawn_prose
            from .provider_recovery import request_unit
            from ..providers.base import ProviderError
            if resume_wiki is not None or resume_extraction is not None:
                raise ValueError('OpenWiki requires selected native stage evidence, not a legacy completed-stage shortcut')
            prior_wiki = previous.get('wiki') if previous else None
            checkpoint = None
            if resume_workspace and (Path(resume_workspace)/'native-completion.json').is_file():
                retained = Path(resume_workspace)
                prior_wiki = checkpoint = json.loads((retained/'stage-result.json').read_text())
                meta = prior_wiki['openwiki']
                if (meta['base_content'] != source_set.content_commit or meta['evidence_identity'] != source_set.evidence_identity
                        or prior_wiki['recorded_at'] != recorded_at or meta['model_profile'] != wiki_model_profile):
                    raise ValueError('incompatible retained Wiki checkpoint')
                # Reconstruct through the existing no-author path and resolve every Claim again.
                agent = None
                resume_workspace = None
                retained_pages = [json.loads(p.read_text()) for p in retained.parent.glob('extraction-page-*.json')]
            stage = OpenWikiStage(resume_workspace or evidence/'workspace', openwiki_root=openwiki_root)
            original = (source_set.content_commit, source_set.evidence_identity, recorded_at, correction_instructions)
            async def author(correction=None):
                with request_unit('wiki', original, correction=bool(correction)):
                    return await stage.run_agent(source_set, source_records, agent, recorded_at=recorded_at,
                        previous=prior_wiki, resume=bool(resume_workspace),
                        model_profile=wiki_model_profile, correction_instructions=correction or correction_instructions)
            try:
                wiki = await author()
            except ProviderError as error:
                if error.code != 'wiki_blocked':
                    raise

                def blocked(reason, stop=error):
                    return ProviderError('wiki_blocked', f'Wiki author stopped {reason} ({stop}). Inspect the retained attempt.',
                                         delivery='received')

                if (previous_commit or resume_workspace or correction_instructions or checkpoint
                        or not planning_only(stage.workspace, source_set)):
                    raise blocked('with unverified effects') from error
                if Publications(store).ready() or git(store.root, 'rev-parse', 'HEAD') != source_set.content_commit:
                    raise blocked('before planning and the import base changed') from error
                if not tracked.recovery or not tracked.recovery.policy.corrections or tracked.recovery.policy.max_attempts < 2:
                    raise blocked('before planning with no correction budget') from error
                # Keep the first evidence and its absolute trace paths intact.
                stage = OpenWikiStage(evidence/'corrected-workspace', openwiki_root=openwiki_root)
                try:
                    wiki = await author('The previous run stopped before planning. Read one document per call, '
                                        'note the relevant line ranges and proceed to the plan after the last source.')
                except ProviderError as correction_error:
                    if correction_error.code == 'attempt_limit':
                        raise blocked('before planning with no correction budget') from correction_error
                    if correction_error.code == 'wiki_blocked':
                        raise blocked('again after the single planning correction', correction_error) from correction_error
                    raise
            if checkpoint is not None:
                # The no-author pass validates files and provenance. Preserve the original finish receipt and removals.
                if (any(checkpoint[k] != wiki[k] for k in ('sources', 'pages', 'references', 'native_claims'))
                        or checkpoint['openwiki']['resolved_claims'] != wiki['openwiki']['resolved_claims']
                        or sorted(remove_sources) != checkpoint['removed_sources']):
                    raise ValueError('incompatible retained Wiki result')
                validate_withdrawn_prose((previous or {}).get('wiki', {}), checkpoint)
                wiki = checkpoint
                save('workspace/stage-result', wiki)
                save('workspace/native-completion', wiki['native_responses']['native_completion'])
        elif resume_wiki is not None:
            validate_source_records(resume_wiki['sources'])
            if remove_sources and (resume_wiki.get('removed_sources') != list(remove_sources)
                    or set(remove_sources) & {source['filename'] for source in resume_wiki.get('sources', [])}):
                raise ValueError('completed Wiki reuse is incompatible with explicit source removal')
            wiki=copy.deepcopy(resume_wiki)
        else:
            if agent is None:raise ValueError('native agent required unless explicitly resuming completed Wiki')
            if resume_workspace:
                retained=json.loads((Path(resume_workspace).parent/'execution.json').read_text())
                if retained['previous_commit']!=previous_commit:
                    raise ValueError('resume selected Git content differs from retained stage')
            wiki=await WikiStage(resume_workspace or evidence/'workspace').run_agent(sources,agent,recorded_at=recorded_at,previous=previous.get('wiki') if previous else None,resume=bool(resume_workspace),remove_sources=remove_sources)
        if not wiki.get('pages') and (source_set is None or source_set.canonical):raise ValueError('completed Wiki must contain pages')
        save('wiki',wiki);execution['stages']['wiki_seconds']=time.monotonic()-begin
        begin=time.monotonic()
        from .extraction_passage import openwiki_passage, OPENWIKI_PASSAGE_VERSION
        def wiki_pages(bundle):
            is_native=bundle.get('compiler')=='openwiki-code-brain'
            return {str(Path(p['path'])/p['filename']) if p['path'].endswith('/') else p['path']:(openwiki_passage(p['content']) if is_native else p['content'])
                    for p in bundle['pages']}
        extraction_profile=({**model_profile,'openwiki_passage_version':OPENWIKI_PASSAGE_VERSION}
                            if source_set is not None and model_profile is not None else model_profile)
        if source_set is not None:
            from .openwiki_extraction import extract_native
            extraction=extract_native(wiki,wiki_pages(wiki),tracked,
                previous=combine_pages(retained_pages, True) if retained_pages else (previous or {}).get('extraction'),
                previous_wiki=wiki_pages(previous['wiki']) if previous and 'wiki' in previous else None,
                model_profile=extraction_profile,max_workers=extract_workers,retain=save)
        else:
            extraction=copy.deepcopy(resume_extraction) if resume_extraction is not None else extract_wiki(
                wiki_pages(wiki),tracked,
                previous=previous.get('extraction') if previous else None,
                previous_wiki=wiki_pages(previous['wiki']) if previous and 'wiki' in previous else None,
                model_profile=extraction_profile,max_workers=extract_workers)
        validate_mandatory_extraction(extraction)
        save('extraction',extraction);execution['stages']['extract_seconds']=time.monotonic()-begin
        begin=time.monotonic()
        if source_set is not None:
            from .openwiki_extraction import resolve_native_relations
            relations=resolve_native_relations(extraction,tracked,previous=previous.get('relations') if previous else None,
                                               model_profile=relation_model_profile,ontology_language=ontology_language)
        else:
            relations=resolve_relations(extraction,tracked,previous=previous.get('relations') if previous else None,
                                        model_profile=relation_model_profile,ontology_language=ontology_language)
        save('relations',relations);execution['stages']['relations_seconds']=time.monotonic()-begin
        errors=[c['error'] for c in relations['model_calls'] if c.get('error') and not c.get('optional_refinement')]
        if errors:raise RuntimeError('native relation transport failed: '+'; '.join(errors))
        for call in relations['model_calls']:
            if call.get('optional_refinement'):
                continue
            parsed = call.get('parsed', {})
            if call.get('incomplete') or any(parsed.get(k) for k in ('malformed', 'skipped', 'truncated')):
                raise RuntimeError('incomplete mandatory native relation output')
        begin=time.monotonic()
        if previous_commit:
            git(store.root,'checkout','--detach',previous_commit)
        candidate=store.snapshot(wiki,extraction,{'native_ingest':execution,'model_calls':calls},recorded_at=recorded_at,relation_bundle=relations,source_set=source_set)
        if previous:
            compiled=candidate['commit'];fresh=store.read(compiled)
            manifest={**fresh['manifest'],**binding}
            metadata['compiled_snapshot']=compiled
            metadata['wiki_impact']=compilation_impact(previous,fresh,previous_commit,compiled)
            result=commit_files(store.root,compiled,{'manifest.json':manifest,'proposal.json':metadata},
                                [compiled],'Retain native revision review context')
            git(store.root,'update-ref','refs/poc9/proposals/'+result,result)
            candidate={'commit':result,**manifest}
        execution['stages']['git_seconds']=time.monotonic()-begin
        execution.update(status='completed',candidate=candidate);save('candidate',candidate)
        return execution
    except Exception as exc:
        execution.update(status='failed',error=str(exc));raise
    finally:
        execution['elapsed_seconds']=time.monotonic()-started;save('execution',execution)
