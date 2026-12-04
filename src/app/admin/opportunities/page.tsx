"use client";
import ExternalLinkIcon from "../../../components/ExternalLinkIcon";
import CommunityDiscoveryPanel from "../../../components/CommunityDiscoveryPanel";
import OpportunityWorkerStatus, { type OpportunityResearchStatus } from "../../../components/OpportunityWorkerStatus";
import { useEffect, useState, useRef, type FormEvent } from "react";
import Link from "next/link";
import { createClient } from "../../../lib/supabase/client";
import { VENDOR_CATEGORIES, safeExternalUrl, statusLabel } from "../../../lib/opportunities";

import { deadlineForInput, deadlineForSave } from "../../../lib/opportunityDeadline";

type ResearchSuggestions={application_url?:string;source_url:string;checked_at:string;fields:{booth_fee?:number;application_fee?:number;deposit?:number;deadline?:string;fee_notes?:string;eligibility?:string};notes:string;form_readable:boolean;complete:boolean};
type Draft={research_suggestions?:ResearchSuggestions;id?:string;title:string;organizer:string;city:string;state:string;venue:string;starts_on:string;ends_on:string;deadline:string;application_url:string;source_url:string;categories:string[];booth_fee:string;application_fee:string;deposit:string;fee_notes:string;eligibility:string;research_notes:string;market_id:string;availability:string;publication:string;new_market_name:string;new_market_slug:string;new_market_description:string;automation_hold:boolean;review_state?:string;review_reason?:string;published_at?:string|null;last_checked_at?:string;verification_policy?:string};
const blank:Draft={title:"",organizer:"",city:"",state:"NC",venue:"",starts_on:"",ends_on:"",deadline:"",application_url:"",source_url:"",categories:[],booth_fee:"",application_fee:"",deposit:"",fee_notes:"",eligibility:"",research_notes:"",market_id:"",availability:"needs_recheck",publication:"draft",new_market_name:"",new_market_slug:"",new_market_description:"",automation_hold:false};
type Market={id:string;name:string;city:string;organizer:string|null};
type DiscoveryLead={id:string;target_url:string;source_url:string;title:string;organizer:string;city:string;notes:string;first_seen:string;last_seen:string;review_state:string;research_status?:string;research_reason?:string;last_researched_at?:string|null};
// A source outage is not a request to reapprove an otherwise published listing.
// Keep all organizer, date, application and source-content conflicts in the action queue.
function isRoutineVerificationNotice(item:Draft):boolean {
 if(item.publication!=="published"||item.automation_hold)return false;
 if(item.review_state==="verification_notice")return true;
 if(item.review_state!=="needs_review")return false;
 const reason=(item.review_reason??"").trim();
 return reason==="Official source could not be read reliably. The next successful run can resolve this automatically."
   || /^Application could not be read by the public worker \(HTTP (401|403|408|429|500|502|503|504)\)\.$/.test(reason);
}
function needsHumanReview(item:Draft):boolean {
 return !item.automation_hold&&item.publication!=="archived"&&item.review_state==="needs_review"&&!isRoutineVerificationNotice(item);
}

export default function AdminOpportunities(){
 const [access,setAccess]=useState("loading"),[items,setItems]=useState<Draft[]>([]),[markets,setMarkets]=useState<Market[]>([]),[draft,setDraft]=useState<Draft>(blank),[confirmed,setConfirmed]=useState(false),[newProfile,setNewProfile]=useState(false),[busy,setBusy]=useState(false),[message,setMessage]=useState(""),[error,setError]=useState("");
 const authEpoch=useRef(0);
 const originalDeadline=useRef("");
 const editorRef=useRef<HTMLFormElement>(null);
 const editorToggleRef=useRef<HTMLButtonElement>(null);
 const [editorOpen,setEditorOpen]=useState(false);
 const restoreEditorFocus=useRef(false);
 useEffect(()=>{if(restoreEditorFocus.current&&!editorOpen&&!busy){restoreEditorFocus.current=false;editorToggleRef.current?.focus({preventScroll:true});}},[editorOpen,busy]);
 const [research,setResearch]=useState<OpportunityResearchStatus|null>(null),[queue,setQueue]=useState("needs_review");
 const [discoveryLeads,setDiscoveryLeads]=useState<DiscoveryLead[]>([]);
 const [refreshing,setRefreshing]=useState(false);
 async function load(){const epoch=authEpoch.current;const client=createClient();const status=await client.rpc("btb_admin_research_status");if(status.error)throw status.error;const {data,error}=await client.rpc("btb_admin_opportunities");if(error)throw error;const response=await client.from("markets").select("id,name,city,organizer").order("name");if(response.error)throw response.error;
 const discovered=await client.rpc("btb_admin_discovery_leads");if(discovered.error)throw discovered.error;
 if(epoch===authEpoch.current){setItems(data);setMarkets(response.data);setResearch(status.data);setDiscoveryLeads(discovered.data??[]);}}
 useEffect(()=>{let active=true;const epoch=authEpoch.current;const client=createClient();void(async()=>{try{const {data,error}=await client.rpc("btb_is_admin");if(error||!data){if(active)setAccess("denied");return;}await load();if(active&&epoch===authEpoch.current)setAccess("ready");}catch{if(active){setAccess("error");setError("Could not load admin opportunities. Check sign-in and the SQL migration.");}}})();const {data:{subscription}}=client.auth.onAuthStateChange((event)=>{if(event==="SIGNED_OUT"&&active){authEpoch.current++;setAccess("denied");setItems([]);setDraft(blank);setResearch(null);setDiscoveryLeads([]);setEditorOpen(false);}});return()=>{active=false;subscription.unsubscribe();};},[]);
 async function refreshResearch(){
  setRefreshing(true);
  setError("");
  try{await load();}
  catch{setError("Unable to refresh worker status.");}
  finally{setRefreshing(false);}
 }
 async function toggleResearch(){if(!research||busy)return;setBusy(true);setError("");try{const {error}=await createClient().rpc("btb_admin_research_enabled",{p_enabled:!research.enabled});if(error)throw error;await load();}catch{setError("Could not change automatic updates. Please try again.");}finally{setBusy(false);}}
 async function markLead(id:string,state:"ignored"|"resolved"){if(busy)return;setBusy(true);setError("");try{
  const {error}=await createClient().rpc("btb_admin_update_discovery_lead",{p_id:id,p_state:state});
  if(error)throw error;await load();
 }catch{setError("Could not update the discovery lead.");}finally{setBusy(false);}}
 function openLeadDraft(lead:DiscoveryLead){setEditorOpen(true);setDraft({...blank,title:lead.title,organizer:lead.organizer,city:lead.city,
  application_url:lead.target_url,source_url:lead.source_url,
  research_notes:lead.notes,publication:"draft"});setConfirmed(false);setNewProfile(false);
  setMessage("Discovery links are not verified applications. Confirm the exact event date, deadline, source, and market before saving or publishing.");
  setError("");requestAnimationFrame(()=>editorRef.current?.scrollIntoView({behavior:"smooth",block:"start"}));}
 function edit(item:Draft){
  setEditorOpen(true);
  const suggestions=item.research_suggestions;
  const values={...item};const warnings:string[]=[];
  if(suggestions){
   for(const key of ["booth_fee","application_fee","deposit"] as const){const found=suggestions.fields[key];if(found!==undefined){if(values[key]===null||values[key]===undefined||values[key]==="")values[key]=String(found);else if(Number(values[key])!==found)warnings.push(`${key.replaceAll("_"," ")}: saved amount retained; source suggests $${found.toFixed(2)}.`);}}
   if(suggestions.fields.deadline){if(!values.deadline)values.deadline=suggestions.fields.deadline;else if(Date.parse(values.deadline)!==Date.parse(suggestions.fields.deadline))warnings.push(`Saved deadline retained; researched cutoff: ${new Date(suggestions.fields.deadline).toLocaleString("en-US",{timeZone:"America/New_York"})}.`);}
   for(const key of ["fee_notes","eligibility"] as const){const found=suggestions.fields[key];if(found&&!values[key]?.includes(found)){const merged=[values[key],found].filter(Boolean).join("\n");if(merged.length<=2000)values[key]=merged;else warnings.push(`${key==="fee_notes"?"Fee notes":"Requirements"} exceed the field limit; read the research below before saving.`);}}
  }
  originalDeadline.current=values.deadline??"";
  setDraft({...blank,...values,deadline:deadlineForInput(values.deadline??""),booth_fee:values.booth_fee==null?"":String(values.booth_fee),application_fee:values.application_fee==null?"":String(values.application_fee),deposit:values.deposit==null?"":String(values.deposit),market_id:values.market_id??"",automation_hold:typeof values.automation_hold==="boolean"?values.automation_hold:true});
  setConfirmed(false);setNewProfile(false);setError("");setMessage(suggestions?"Researched facts have been loaded into empty fields and added to the public notes. Review the source before saving. "+warnings.join(" "):"");
  requestAnimationFrame(()=>{editorRef.current?.focus({preventScroll:true});editorRef.current?.scrollIntoView({behavior:"smooth",block:"start"});});
 }

 function update(key:keyof Draft,value:string){setDraft(previous=>({...previous,[key]:value}));setConfirmed(false);}
 async function save(event:FormEvent){event.preventDefault();if(busy)return;setError("");setMessage("");if(draft.ends_on<draft.starts_on){setError("End date must be on or after the start date.");return;}if(!safeExternalUrl(draft.application_url)||!safeExternalUrl(draft.source_url)){setError("Use complete https:// source and application links without embedded credentials.");return;}
 let deadline:string;try{deadline=deadlineForSave(draft.deadline,originalDeadline.current);}catch(cause){setError(cause instanceof Error?cause.message:"Choose a valid deadline.");return;}
 if(draft.publication==="published"&&(!confirmed||(!draft.market_id&&!newProfile))){setError("Confirm source verification and choose an existing market or explicitly create a new one.");return;}
 setBusy(true);try{const data={...draft,deadline,market_id:newProfile?"":draft.market_id};const {error}=await createClient().rpc("btb_admin_save_opportunity",{p_id:draft.id??null,p_data:data,p_confirm_verified:confirmed});if(error)throw error;await load();setDraft(blank);setConfirmed(false);setNewProfile(false);originalDeadline.current="";setEditorOpen(false);restoreEditorFocus.current=true;setMessage(draft.automation_hold?"Opportunity saved with a manual hold. The worker will skip this listing until automatic verification is allowed.":"Opportunity saved. Automatic verification is allowed for this listing; supported sources will be checked on a future worker run.");}catch(cause){setError(cause instanceof Error?cause.message:(cause as {message?:string}).message??"Unable to save opportunity.");}finally{setBusy(false);}}
 const decisionCount=items.filter(needsHumanReview).length;
 const discoveryGroups=Array.from(discoveryLeads.reduce((map,lead)=>{
  // A lead is a URL, not a dated event. Group its research links by the official
  // organizer and locality without merging their separate verification states.
  const name=lead.organizer.trim()||"Unknown organizer";
  const city=lead.city.trim();
  const key=`${name.toLocaleLowerCase("en-US")}::${city.toLocaleLowerCase("en-US")}`;
  const group=map.get(key);
  if(group)group.leads.push(lead);
  else map.set(key,{key,name,city,leads:[lead]});
  return map;
 },new Map<string,{key:string;name:string;city:string;leads:DiscoveryLead[]}>()).values());
 const input="mt-2 w-full border border-[#252521]/25 bg-[#FFFCF6] px-3 py-3 text-sm outline-none focus:border-[#07472B]";
 function field(key:keyof Draft,label:string,type="text",required=false){return <label className="block text-sm font-semibold">{label}<input className={input} type={type} required={required} value={String(draft[key]??"")} min={type==="number"?"0":undefined} step={type==="number"?"0.01":undefined} onChange={event=>update(key,event.target.value)}/></label>;}
 if(access!=="ready")return <main className="mx-auto max-w-4xl px-6 py-16"><h1 className="heritage-heading text-4xl">Application opportunities</h1><p className="mt-6" role="status">{access==="loading"?"Checking admin access…":error||"Sign in with your administrator account to manage opportunities."}</p><Link href="/login" className="mt-5 inline-block underline">My Account →</Link></main>;
 return <main className="mx-auto max-w-6xl px-6 py-14"><p className="heritage-label">Behind the scenes</p><h1 className="heritage-heading mt-4 text-4xl">Application opportunities.</h1><p className="mt-5 max-w-3xl leading-relaxed text-[#55554E]">Review research drafts, verify the official application, and link each event to its market history. Publishing does not imply every vendor category has space.</p>
 {error&&<p role="alert" className="mt-6 border-l-2 border-[#07472B] bg-[#E9E7DA] p-4">{error}</p>}{message&&<p role="status" className="mt-6 bg-[#E9E7DA] p-4">{message}</p>}
 {research&&<OpportunityWorkerStatus
  research={research}
  opportunities={items}
  decisions={decisionCount}
  leads={discoveryLeads.length}
  busy={busy}
  refreshing={refreshing}
  onToggle={()=>void toggleResearch()}
  onRefresh={()=>void refreshResearch()}
  onReviewListings={()=>setQueue("needs_review")}
 />}

 <CommunityDiscoveryPanel />
 <section className="mt-12" aria-label="Triangle market discovery leads">
 <h2 id="opportunity-leads" tabIndex={-1} className="scroll-mt-24 font-serif text-3xl font-bold">Vendor lead research</h2>
 <p className="mt-3 text-sm leading-relaxed text-[#55554E]">The worker independently monitors research links from official Triangle sources, follows supported vendor forms and fee documents, and publishes vendor opportunities when current application evidence is sufficient. Calendar-only pages, unrelated public-art or government forms, closed applications, and unverified links remain in the private monitoring/audit records—not your action queue. A source link by itself is never a confirmed open vendor application. This section is reserved for exceptional findings that genuinely require an administrative decision.</p>
 <p className="mt-3 text-sm font-semibold">{discoveryLeads.length===0?"No vendor-application leads need your review":discoveryGroups.length+" organizer groups with "+discoveryLeads.length+" unresolved application leads"}</p>
 {discoveryGroups.length>0&&<div className="mt-5 space-y-3">{discoveryGroups.map(group=><article key={group.key} className="border border-[#252521]/20 p-4 sm:p-5">
  <h3 className="font-serif text-xl font-bold">{group.name}</h3>
  <p className="mt-1 text-sm text-[#55554E]">{group.city} · {group.leads.length} application {group.leads.length===1?"link":"links"} requiring verification</p>
  <p className="mt-2 text-sm text-[#55554E]">These are research links for the same market, not separate confirmed events. Distinct dates or application types still require individual verification.</p>
  <details className="mt-3" open={group.leads.length===1}>
   <summary className="cursor-pointer py-2 text-sm font-semibold text-[#07472B]">Review {group.leads.length===1?"application lead":`${group.leads.length} application leads`}</summary>
   <div className="mt-2 divide-y divide-[#252521]/15 border-t border-[#252521]/15">{group.leads.map(lead=><div key={lead.id} className="py-4 first:pt-3 last:pb-1">
    <h4 className="font-semibold">{lead.title}</h4>
    <p className="mt-1 text-xs text-[#626C57]">Discovered {new Date(lead.first_seen).toLocaleDateString()}</p>
    {lead.research_reason
     ? <div className="mt-2 border-l-2 border-[#626C57] pl-3 text-sm">
        <p className="font-semibold">Research result: {(lead.research_status??"needs_evidence").replaceAll("_"," ")}</p>
        <p className="mt-1 leading-relaxed">{lead.research_reason}</p>
        {lead.last_researched_at&&<p className="mt-1 text-xs text-[#626C57]">Checked {new Date(lead.last_researched_at).toLocaleString("en-US",{timeZone:"America/New_York"})}</p>}
       </div>
     : <p className="mt-2 text-sm">{lead.notes}</p>}
    <div className="mt-3 flex flex-wrap items-center gap-4 text-sm">
     {safeExternalUrl(lead.target_url)&&<a href={lead.target_url} target="_blank" rel="noopener noreferrer" className="font-semibold text-[#07472B] underline">Open application lead</a>}
     {safeExternalUrl(lead.source_url)&&<a href={lead.source_url} target="_blank" rel="noopener noreferrer" className="text-[#07472B] underline">Official source</a>}
     <button type="button" onClick={()=>openLeadDraft(lead)} className="font-semibold text-[#07472B] underline">Use in draft editor</button>
     <button type="button" disabled={busy} onClick={()=>void markLead(lead.id,"resolved")} className="text-[#07472B] underline disabled:opacity-50">Mark reviewed</button>
     <button type="button" disabled={busy} onClick={()=>void markLead(lead.id,"ignored")} className="text-[#55554E] underline disabled:opacity-50">Ignore</button>
    </div>
   </div>)}</div>
  </details>
 </article>)}</div>}
 </section>
 <h2 id="opportunity-review" tabIndex={-1} className="mt-12 scroll-mt-24 font-serif text-3xl font-bold">Research and published listings</h2><p className="mt-3 text-sm leading-relaxed text-[#55554E]">Only new listings and meaningful conflicts belong in Needs Your Decision. Temporary source-access failures for already published opportunities appear under Verification notices instead; they do not by themselves mean an approval was revoked. Organizer identity conflicts, missing application facts, and changed details still need investigation before being dismissed.</p><p className="mt-3 text-sm text-[#626C57]">{items.length} records · {decisionCount} need your decision · {items.filter(isRoutineVerificationNotice).length} routine verification notices. Clear results publish automatically after worker setup.</p><label className="mt-5 block max-w-sm text-sm font-semibold">Show listings<select className={input} value={queue} onChange={event=>setQueue(event.target.value)}><option value="needs_review">Needs Your Decision</option><option value="verification_notices">Verification notices</option><option value="category_followup">Category follow-up</option><option value="verified">Verified</option><option value="held">Manual holds</option><option value="all">All listings</option></select></label>{queue==="verification_notices"&&<p className="mt-4 text-sm text-[#55554E]">These published listings could not be fully rechecked. Previous approval is retained, but application availability has not been freshly confirmed. These notices do not require reapproval. Recheck the official application if time-sensitive.</p>}<div className="mt-6 space-y-3">{items.filter(item=>queue==="all"||(queue==="needs_review"?needsHumanReview(item):queue==="verification_notices"?isRoutineVerificationNotice(item):queue==="category_followup"?!item.automation_hold&&item.publication!=="archived"&&item.review_reason?.startsWith("Category follow-up:"):queue==="held"?item.automation_hold:!item.automation_hold&&item.publication!=="archived"&&item.review_state===queue)).map(item=><article key={item.id} className="border border-[#252521]/20 p-5"><div className="flex flex-wrap items-center justify-between gap-4"><div><h3 className="font-serif text-xl font-bold">{item.title}</h3><p className="mt-2 text-sm">{item.city} · {item.starts_on} · {item.publication} · {item.availability}{item.automation_hold?" · Manual hold — worker skips this listing":" · Automatic checks allowed"}{!item.market_id?" · Market profile not linked":""}</p></div><button onClick={()=>edit(item)} className="min-h-11 font-semibold text-[#07472B] underline">Review / edit →</button></div>{item.review_reason&&<p className="mt-4 border-l-2 border-[#07472B] bg-[#E9E7DA] p-3 text-sm">{item.review_reason}</p>}<p className="mt-3 text-xs text-[#626C57]">{item.last_checked_at?`Last worker check: ${new Date(item.last_checked_at).toLocaleString()}`:"No worker check yet"}{item.verification_policy?` · ${item.verification_policy}`:""}</p></article>)}</div>
 <section className="heritage-card mt-8"><h2><button ref={editorToggleRef} type="button" aria-expanded={editorOpen} aria-controls="opportunity-editor" disabled={busy} onClick={()=>setEditorOpen(previous=>!previous)} className="flex min-h-11 w-full flex-wrap items-center justify-between gap-3 text-left disabled:opacity-50"><span className="font-serif text-2xl font-bold">{draft.id?`Edit opportunity: ${draft.title}`:"New opportunity"}</span><span className="text-sm font-semibold text-[#07472B]">{editorOpen?"Collapse −":"Expand +"}</span></button></h2>{!editorOpen&&<p className="mt-2 text-sm text-[#626C57]">{draft.id?"Your current edit is kept while the form is collapsed.":"Expand to add an opportunity, or choose Review / edit on a listing above."}</p>}
 <form id="opportunity-editor" hidden={!editorOpen} ref={editorRef} tabIndex={-1} aria-label={draft.id?"Edit opportunity":"New opportunity"} onSubmit={save} className="mt-6 scroll-mt-8"><fieldset disabled={busy}><legend className="sr-only">{draft.id?"Edit opportunity":"New opportunity"}</legend>{draft.research_suggestions&&<div className="mt-5 border-l-2 border-[#AD573B] bg-[#E9E7DA] p-4 text-sm leading-relaxed"><h3 className="font-semibold">Researched details — review required</h3><p className="mt-2">{draft.research_suggestions.notes}</p><p className="mt-2">{draft.research_suggestions.form_readable?"Public application text was readable.":"The application could not be read publicly. Facts below come from the organizer’s public event page."} This does not refresh the public verification date.</p><a href={safeExternalUrl(draft.research_suggestions.source_url)??undefined} target="_blank" rel="noopener noreferrer" className="mt-2 inline-flex min-h-11 items-center font-semibold text-[#07472B] underline">Review researched source <ExternalLinkIcon /></a>{draft.research_suggestions.application_url&&safeExternalUrl(draft.research_suggestions.application_url)&&<a href={safeExternalUrl(draft.research_suggestions.application_url)!} target="_blank" rel="noopener noreferrer" className="ml-4 mt-2 inline-flex min-h-11 items-center font-semibold text-[#07472B] underline">Review application <ExternalLinkIcon /></a>}<details className="mt-2"><summary className="cursor-pointer py-2 font-semibold">See collected facts</summary><pre className="mt-2 whitespace-pre-wrap break-words font-sans text-xs">{Object.entries(draft.research_suggestions.fields).map(([key,value])=>`${key.replaceAll("_"," ")}: ${value}`).join("\n\n")}</pre></details></div>}<div className="mt-6 grid gap-5 md:grid-cols-2">
 {field("title","Event title","text",true)}{field("organizer","Organizer","text",true)}{field("city","City","text",true)}{field("state","State","text",true)}{field("venue","Venue / address")}{field("deadline","Application deadline (optional)","date")}{field("starts_on","Event starts","date",true)}{field("ends_on","Event ends","date",true)}{field("application_url","Official application URL","url",true)}{field("source_url","Verification source URL","url",true)}{field("booth_fee","Published booth / table fee (blank if unknown)","number")}{field("application_fee","Application fee (blank if unknown)","number")}{field("deposit","Deposit (blank if unknown)","number")}
 <label className="text-sm font-semibold">Vendor application status<select className={input} value={draft.availability} onChange={event=>update("availability",event.target.value)}>{["open","announced","limited","waitlist","closed","needs_recheck"].map(status=><option key={status} value={status}>{status==="needs_recheck"?"Needs verification":statusLabel(status)}</option>)}</select></label>
 <label className="md:col-span-2 text-sm font-semibold">Link to existing market<select className={input} disabled={newProfile} value={draft.market_id} onChange={event=>update("market_id",event.target.value)}><option value="">Choose the correct market profile…</option>{markets.map(market=><option key={market.id} value={market.id}>{market.name} — {market.city}{market.organizer?` (${market.organizer})`:""}</option>)}</select></label>
 <label className="flex items-center gap-3 md:col-span-2 text-sm"><input type="checkbox" checked={newProfile} onChange={event=>{setNewProfile(event.target.checked);setConfirmed(false);}}/>This is a new one-off event or series: explicitly create a verified market profile when publishing.</label>
 {newProfile&&<>{field("new_market_name","New market profile name","text",true)}{field("new_market_slug","Unique lowercase profile slug","text",true)}<label className="md:col-span-2 text-sm font-semibold">Neutral public market description<textarea className={input} minLength={20} required value={draft.new_market_description} onChange={event=>update("new_market_description",event.target.value)}/></label></>}
 <fieldset className="md:col-span-2"><legend className="text-sm font-semibold">Search groups — select groups with source-listed products</legend><p className="mt-2 text-xs leading-relaxed text-[#626C57]">These are Behind the Booth’s search groups, not the organizer’s exact category names. Record the organizer’s actual product wording and restrictions under eligibility. Food-only evidence does not confirm beverages or food trucks; selecting a group does not approve every product in it.</p><div className="mt-3 flex flex-wrap gap-4">{VENDOR_CATEGORIES.map(category=><label key={category} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.categories.includes(category)} onChange={()=>{setDraft(previous=>({...previous,categories:previous.categories.includes(category)?previous.categories.filter(value=>value!==category):[...previous.categories,category]}));setConfirmed(false);}}/>{category}</label>)}</div></fieldset>
 {([['fee_notes','Fee details, sizes, processing fees, sold-out booth types (public)'],['eligibility','Eligibility / restrictions (public)'],['research_notes','Research notes / discrepancies (private)']] as const).map(([key,label])=><label key={key} className="md:col-span-2 text-sm font-semibold">{label}<textarea className={input} maxLength={key==="research_notes"?4000:2000} rows={3} value={draft[key]} onChange={event=>update(key,event.target.value)}/></label>)}
 <div className="md:col-span-2 border border-[#252521]/20 bg-[#E9E7DA] p-4"><label className="flex items-start gap-3 text-sm font-semibold leading-relaxed"><input className="mt-1" type="checkbox" checked={!draft.automation_hold} onChange={event=>{setDraft(previous=>({...previous,automation_hold:!event.target.checked}));setConfirmed(false);}}/>Keep this opportunity updated automatically</label><p className="mt-2 text-sm leading-relaxed text-[#55554E]">{draft.automation_hold?"Automatic updates are off for this opportunity. You’ll manage it yourself. Application deadlines still expire.":"Checks official sources on the regular schedule. Unclear information comes back to you for review."}</p><p className="mt-2 text-xs leading-relaxed text-[#626C57]">Leave this on for normal use. Turn it off only when you want to manage this listing yourself. Changes take effect when you save.</p>{!draft.automation_hold&&research&&!research.enabled&&<p className="mt-2 text-sm font-semibold text-[#07472B]">Automatic updates are currently paused for the whole site.</p>}</div>
 <label className="text-sm font-semibold">Publication<select className={input} value={draft.publication} onChange={event=>update("publication",event.target.value)}><option value="draft">Draft — private</option><option value="published">Publish on board</option><option value="archived">Archive / remove from board</option></select></label>
 <label className="flex items-start gap-3 text-sm leading-relaxed"><input className="mt-1" type="checkbox" checked={confirmed} onChange={event=>setConfirmed(event.target.checked)}/>I checked the official application now, confirmed the event dates and status, and verified the linked market. This refreshes the last-checked timestamp.</label>
 </div><p className="mt-5 text-xs leading-relaxed text-[#626C57]">Choose the published deadline date. New or changed dates stay active through the end of that date in Eastern time. Existing verified cutoff times are preserved when the date is unchanged. Check the official application for any earlier cutoff. Leave blank if no deadline is published. Availability needs rechecking after seven days. Changing the dates/market of an occurrence with reviews is blocked.</p><div className="mt-6 flex flex-wrap gap-5"><button type="submit" className="heritage-button">{busy?"Saving…":draft.publication==="published"?"Confirm & publish opportunity":"Save opportunity"}</button><button type="button" onClick={()=>{setDraft(blank);setNewProfile(false);setConfirmed(false);originalDeadline.current="";setMessage("");setError("");setEditorOpen(false);requestAnimationFrame(()=>editorToggleRef.current?.focus({preventScroll:true}));}} className="min-h-11 font-semibold text-[#07472B] underline">Cancel</button></div></fieldset></form></section>
 {research&&<details className="mt-10 border-t border-[#252521]/20 pt-6"><summary className="cursor-pointer font-serif text-2xl font-bold">Recent verification decisions</summary><p className="mt-3 text-sm text-[#626C57]">The most recent 100 decisions. Evidence and research notes stay private.</p><div className="mt-5 space-y-3">{research.audit.map(row=><article key={row.id} className="border border-[#252521]/15 p-4 text-sm"><p className="font-semibold">{row.title??"Automation settings"} · {row.action}</p><p className="mt-2">{row.reason}</p><p className="mt-2 text-xs text-[#626C57]">{new Date(row.created_at).toLocaleString()}</p>{row.evidence?.source_url&&safeExternalUrl(row.evidence.source_url)&&<a href={row.evidence.source_url} target="_blank" rel="noopener noreferrer" className="mt-2 inline-block font-semibold underline">Verification source <ExternalLinkIcon /></a>}{row.evidence?.excerpt&&<p className="mt-2 text-xs text-[#626C57]">Source excerpt: {row.evidence.excerpt}</p>}</article>)}</div></details>}
 </main>;
}
