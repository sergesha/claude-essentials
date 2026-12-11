use std::io::Read;
fn prepare(input: &serde_json::Value) -> serde_json::Value {
    let messages = utopia_extract::open::build_open_messages(
        input["filename"].as_str().expect("filename required"), &[], None,
        input["text"].as_str().expect("text required"));
    serde_json::to_value(messages).expect("messages serialize")
}
fn parse(raw: &str) -> Result<serde_json::Value, String> {
    let x = utopia_extract::open::parse_open_response(raw).map_err(|e| e.to_string())?;
    Ok(serde_json::json!({
        "entities": x.entities.iter().map(|e| serde_json::json!({"name":e.name,"kind":e.kind,"named":e.named})).collect::<Vec<_>>(),
        "statements": x.statements.iter().map(|s| serde_json::json!({
            "subject":s.subject,"phrase":s.phrase,"object":s.object,"value":s.value,
            "qualifiers":s.qualifiers,"when":s.when,"ended":s.ended,"quote":s.quote
        })).collect::<Vec<_>>(),
        "names": x.names.iter().map(|n| serde_json::json!({"entity":n.entity,"name":n.name,"quote":n.quote})).collect::<Vec<_>>(),
        "time": x.time, "skipped":x.skipped,"truncated":x.truncated
    }))
}
// Native helper output is provisional: the Atlas admitted-binding boundary must
// verify units, lexical fidelity, precision and evidence before any projection.
fn normalize(input: &serde_json::Value) -> Result<serde_json::Value, String> {
    use serde_json::{json, Value};
    use utopia_extract::{attribute_value, normalize_attr_value, read_time};
    let datatype = input["datatype"].as_str().ok_or("datatype required")?;
    if !matches!(datatype, "number" | "date" | "text") {
        return Err("unsupported normalization datatype".into());
    }
    let unit = match input.get("declared_unit") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) if !s.trim().is_empty() && datatype == "number" => Some(s.as_str()),
        _ => return Err("declared_unit must be a nonempty string for number, or null".into()),
    };
    let raw = input.get("raw").ok_or("raw value required")?;
    // In particular, never retry a rejected declared-unit result without it.
    let value = match unit {
        Some(_) => attribute_value(datatype, unit, raw),
        None => normalize_attr_value(datatype, raw),
    };
    let temporal = if datatype == "date" && value.is_some() {
        raw.as_str().and_then(read_time).map(|(t, precision)|
            json!({"utc": t.to_rfc3339(), "precision": precision}))
    } else { None };
    Ok(json!({"status": if value.is_some() {"native_provisional"} else {"native_rejected"},
        "value": value, "temporal": temporal}))
}

fn ontology_language(input: &serde_json::Value) -> Result<&str, String> {
    match input.get("ontology_language") {
        None => Ok("en"), // Explicit product initialization default, never fallback for unsupported input.
        Some(serde_json::Value::String(s)) if s == "en" => Ok(s),
        _ => Err("unsupported ontology_language: expected en".into()),
    }
}

fn native(mode: &str, input: &serde_json::Value) -> Result<serde_json::Value, String> {
    use utopia_extract::{phrase_align as pa, ontology_agent as oa};
    if mode == "normalize" { return normalize(input); }
    let language = ontology_language(input)?;
    let rows=input["items"].as_array().ok_or("items required")?;
    let catalog=input["catalog"].as_array().ok_or("catalog required")?;
    let string = |v: &serde_json::Value| v.as_str().unwrap_or("").to_owned();
    let examples: Vec<Vec<String>>=rows.iter().map(|r| r["examples"].as_array().map(|a|a.iter().map(string).collect()).unwrap_or_default()).collect();
    let quotes: Vec<Vec<String>>=rows.iter().map(|r| r["quotes"].as_array().map(|a|a.iter().map(string).collect()).unwrap_or_default()).collect();
    fn classes<'a>(entry: &'a serde_json::Value, field: &str) -> Vec<&'a str> {
        entry["typed"][field].as_array().or_else(|| entry["native_proposal"][field].as_array())
            .map(|v| v.iter().filter_map(serde_json::Value::as_str).collect()).unwrap_or_default()
    }
    let descriptions: Vec<String>=catalog.iter().map(|c| {
        let mut description = format!("{} Subject: {}. Object: {}.",c["definition"].as_str().unwrap_or(""),c["subject_role"].as_str().unwrap_or(""),c["object_role"].as_str().unwrap_or(""));
        if let Some(datatype) = c["typed"]["datatype"].as_str() { description.push_str(&format!(" Datatype: {datatype}.")); }
        if let Some(unit) = c["typed"]["declared_unit"].as_str() { description.push_str(&format!(" Declared unit: {unit}.")); }
        description
    }).collect();
    let candidates = |object_is_value: bool, selected: Option<&Vec<serde_json::Value>>| catalog.iter().zip(&descriptions)
        .filter(|(c,_)| c["kind"].as_str().unwrap_or("relation") == if object_is_value {"attribute"} else {"relation"})
        .filter(|(c,_)| selected.is_none_or(|ids| ids.iter().any(|id| id.as_str() == c["id"].as_str())))
        .map(|(c,d)|pa::PropertyCandidate {
        key:c["id"].as_str().unwrap(),label:c["label"].as_str().unwrap_or(c["id"].as_str().unwrap()),description:d,
        kind:c["kind"].as_str().unwrap_or("relation"),temporal:c["temporal"].as_str().unwrap_or("unspecified"),domains:classes(c,"domains"),ranges:classes(c,"ranges"),via:vec![]
    }).collect();
    let items:Vec<_>=rows.iter().enumerate().map(|(i,r)|pa::PhraseItem {
        id:r["id"].as_i64().unwrap(),phrase:r["phrase"].as_str().unwrap_or(""),subject_class:None,object_class:None,
        object_is_value:r["object_is_value"].as_bool().unwrap_or(false),statement_count:1,
        examples:&examples[i],quotes:&quotes[i],candidates:candidates(r["object_is_value"].as_bool().unwrap_or(false),r["candidate_ids"].as_array()),also_allowed:vec![]
    }).collect();
    // The caller may supply real Atlas capability questions for a proposal.
    // The exact same question IDs must be admitted by the native parser.
    let mut question_ids=std::collections::HashSet::new();
    let mut questions=Vec::new();
    if let Some(raw)=input.get("questions") {
        if mode != "proposal_prepare" && mode != "proposal_parse" { return Err("questions require proposal operation".into()); }
        for q in raw.as_array().ok_or("questions must be an array")? {
            let id=q["id"].as_i64().filter(|id|*id>=0).ok_or("invalid question id")?;
            let text=q["text"].as_str().filter(|text|!text.trim().is_empty()).ok_or("invalid question text")?;
            if !question_ids.insert(id){ return Err("duplicate question id".into()); }
            questions.push(oa::QuestionItem{id,text});
        }
    }
    match mode {
        "phrase_prepare"=>Ok(serde_json::to_value(pa::build_phrase_messages(&items)).unwrap()),
        "phrase_parse"=> {
            let (choices,malformed)=pa::parse_phrase_response(input["response"].as_str().ok_or("response required")?,&items).map_err(|e|e.to_string())?;
            Ok(serde_json::json!({"choices":choices.iter().map(|c|serde_json::json!({"id":c.id,"key":c.property.as_ref().map(|p|&p.0),"direction":c.property.as_ref().map(|p|p.1.as_str()),"marks":c.marks.map(|m|m.as_str())})).collect::<Vec<_>>(),"malformed":malformed}))
        },
        "proposal_prepare"=> {
            let signatures:Vec<_>=items.iter().map(|i|oa::OpenSignature{id:i.id,phrase:i.phrase,subject_class:None,object_class:None,object_is_value:i.object_is_value,statement_count:1,examples:i.examples,quotes:i.quotes}).collect();
            let glossary=oa::Glossary{classes:vec![],others:vec![],properties:catalog.iter().zip(&descriptions).map(|(c,d)|(c["id"].as_str().unwrap(),c["label"].as_str().unwrap_or(c["id"].as_str().unwrap()),c["kind"].as_str().unwrap_or("relation"),classes(c,"domains"),classes(c,"ranges"),d.as_str())).collect()};
            Ok(serde_json::to_value(oa::build_proposal_messages(&signatures,&[],&glossary,&questions,language)).unwrap())
        },
        "proposal_parse"=> {
            let ids=items.iter().map(|i|i.id).collect();
            let reply=oa::parse_proposal_response(input["response"].as_str().ok_or("response required")?,&ids,&Default::default(),&question_ids).map_err(|e|e.to_string())?;
            Ok(serde_json::json!({"proposals":reply.proposals.iter().map(|p|{
                let mut row=serde_json::json!({"kind":p.kind,"key":p.key,"label":p.label,"definition":p.definition,"value":p.value,"datatype":p.datatype,"domains":p.domains,"ranges":p.ranges,"signatures":p.signatures});
                if !questions.is_empty(){ row["questions"]=serde_json::json!(p.questions); }
                row
            }).collect::<Vec<_>>(),"existing":reply.existing.iter().map(|e|serde_json::json!({"key":e.key,"direction":e.direction,"signatures":e.signatures})).collect::<Vec<_>>(),"malformed":reply.malformed,"reasons":reply.reasons}))
        },
        _=>Err("unknown native mode".into())
    }
}

fn main() {
    let mut raw = String::new();
    std::io::stdin().read_to_string(&mut raw).unwrap();
    let mode = std::env::args().nth(1).unwrap_or("prepare".into());
    let out = match mode.as_str() {
        "prepare" => prepare(&serde_json::from_str(&raw).expect("input JSON required")),
        "parse" => parse(&raw).expect("invalid extraction response"),
        _ => native(&mode, &serde_json::from_str(&raw).expect("input JSON required")).expect("invalid native request"),
    };
    println!("{}", out);
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn actual_native_prompt_sees_admitted_typed_metadata() {
        let input=serde_json::json!({"items":[{"id":0,"phrase":"revenue","object_is_value":true,"quotes":["$5 billion"]}],"catalog":[{"id":"annual_revenue","label":"Annual revenue","kind":"attribute","definition":"Total revenue","typed":{"datatype":"number","declared_unit":"USD million","domains":["organization"],"ranges":[]}}]});
        for mode in ["phrase_prepare","proposal_prepare"] {
            let messages=native(mode,&input).unwrap(); let prompt=messages[1]["content"].as_str().unwrap();
            assert!(prompt.contains("annual_revenue"));
            assert!(prompt.contains("Annual revenue"));
            assert!(prompt.contains("Datatype: number"));
            assert!(prompt.contains("Declared unit: USD million"));
            assert!(prompt.contains("organization"));
        }
    }
    #[test]
    fn proposal_language_is_explicit_and_does_not_change_source_quotes() {
        let mut input=serde_json::json!({"items":[{"id":0,"phrase":"数量","examples":["设备 重量"],"quotes":["Вес 5 кг; weight 5 kg; 重量5公斤"]}],"catalog":[]});
        let english=native("proposal_prepare", &input).unwrap();
        assert!(english[0]["content"].as_str().unwrap().contains("definition in English"));
        assert!(english[1]["content"].as_str().unwrap().contains("Вес 5 кг; weight 5 kg; 重量5公斤"));
        input["ontology_language"]=serde_json::json!("zh");
        assert!(native("proposal_prepare", &input).is_err());
        input["ontology_language"]=serde_json::json!("ru");
        assert!(native("proposal_prepare", &input).is_err());
        input["ontology_language"]=serde_json::json!(17);
        assert!(native("proposal_prepare", &input).is_err());
    }
    #[test]
    fn native_proposal_questions_render_and_validate_exact_ids() {
        let mut input=serde_json::json!({"items":[{"id":0,"phrase":"weighs","object_is_value":true,"quotes":["The gauge weighs 2 kg."]}],"catalog":[],"questions":[{"id":17,"text":"Which stated weights can be compared?"}],"response":"{\"p\":[{\"kind\":\"property\",\"key\":\"weight\",\"label\":\"Weight\",\"definition\":\"Weight in kg\",\"value\":true,\"datatype\":\"number\",\"s\":[0],\"q\":[17]}],\"existing\":[]}"});
        let prompt=native("proposal_prepare",&input).unwrap();
        assert!(prompt[1]["content"].as_str().unwrap().contains("q17: Which stated weights can be compared?"));
        let accepted=native("proposal_parse",&input).unwrap();
        assert_eq!(accepted["malformed"],0);
        assert_eq!(accepted["proposals"][0]["questions"],serde_json::json!([17]));
        input["questions"][0]["id"]=serde_json::json!(8);
        let rejected=native("proposal_parse",&input).unwrap();
        assert_eq!(rejected["malformed"],1);
        assert_eq!(rejected["proposals"],serde_json::json!([]));
        input["questions"]=serde_json::json!([{"id":8,"text":"Question"},{"id":8,"text":"Duplicate"}]);
        assert!(native("proposal_prepare",&input).is_err());
        input["questions"]=serde_json::json!([{"id":8,"text":" "}]);
        assert!(native("proposal_parse",&input).is_err());
    }
    #[test]
    fn typed_native_results_are_provisional_and_never_fallback_after_rejection() {
        let input=serde_json::json!({"datatype":"number","declared_unit":"USD million","raw":"$5 billion"});
        let out=normalize(&input).unwrap();
        assert_eq!(out["status"],"native_provisional");
        assert_eq!(out["value"].as_f64(),Some(5000.0));
        let mut mismatch=input.clone(); mismatch["raw"]=serde_json::json!("€30 million");
        let out=normalize(&mismatch).unwrap();
        assert_eq!(out["status"],"native_rejected"); assert!(out["value"].is_null());
    }
    #[test]
    fn native_temporal_precision_is_provisional_and_input_types_are_validated() {
        let month=normalize(&serde_json::json!({"datatype":"date","raw":"Sept. 2020"})).unwrap();
        assert_eq!(month["value"],"2020-09"); assert_eq!(month["temporal"]["precision"],"month");
        let clock=normalize(&serde_json::json!({"datatype":"date","raw":"2025-09-30 14:32"})).unwrap();
        assert_eq!(clock["temporal"]["precision"],"day"); // Atlas must not promote this provisional value to a factual instant.
        assert_eq!(clock["status"],"native_provisional");
        assert!(normalize(&serde_json::json!({"datatype":"bogus","raw":"5"})).is_err());
        assert!(normalize(&serde_json::json!({"datatype":"number","declared_unit":17,"raw":"5"})).is_err());
        assert!(normalize(&serde_json::json!({"datatype":"number"})).is_err());
    }
    #[test]
    fn native_alignment_rejects_unknown_keys_and_preserves_direction() {
        let input=serde_json::json!({"items":[{"id":0,"phrase":"is supported by","examples":["Claim is supported by Report"],"quotes":["Report supports Claim"]}],"catalog":[{"id":"supports","definition":"Evidence supports claim","subject_role":"evidence","object_role":"claim"}],"response":"{\"b\":[[0,\"supports\",\"reverse\"]]}"});
        let parsed=native("phrase_parse", &input).unwrap();
        assert_eq!(parsed["choices"][0]["direction"], "reverse");
        let mut unknown=input.clone();unknown["response"]=serde_json::json!("{\"b\":[[0,\"invented\",\"forward\"]]}");
        assert_eq!(native("phrase_parse", &unknown).unwrap()["malformed"],1);
        assert!(native("phrase_prepare", &input).unwrap()[1]["content"].as_str().unwrap().contains("Evidence supports claim"));
    }
    #[test]
    fn parsed_relations_keep_quotes_unknown_time_and_malformed_item_count() {
        let raw = r#"{"e":[["P-31","trial",1]],"s":[["P-31 failed; cause unknown.","P-31","outcome",null,"failed",{"cause":"unknown"},null,null],17],"n":[],"t":[]}"#;
        let out = parse(raw).unwrap();
        assert_eq!(out["statements"][0]["quote"], "P-31 failed; cause unknown.");
        assert_eq!(out["statements"][0]["when"], serde_json::Value::Null);
        assert_eq!(out["skipped"], 1);
        assert_eq!(out["truncated"], false);
        assert!(parse("not JSON").is_err());
    }
    #[test]
    fn prepares_the_actual_wiki_text_instead_of_a_fixed_qualification_fixture() {
        let value = prepare(&serde_json::json!({"filename":"wiki.md","text":"P-14 needs dried feedstock; cause of P-31 unknown."}));
        assert!(value.is_array(), "native extractor messages required");
        let text = value.to_string();
        assert!(text.contains("P-14 needs dried feedstock"));
        assert!(text.contains("cause of P-31 unknown"));
        assert!(text.contains("wiki.md"));
    }
}
