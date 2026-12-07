// Async body loaded only from a verified release pin. No scheduler or direct retry.
// tools: supported exec_command/read_thread/send_message_to_thread adapters.
// settings: root, step, control, event, storage, nativeSendAuthorized.
const stop = (reason, extra = {}) => ({state: 'RECONCILE_OR_STOP', reason, native_send_called: false, ...extra});
const quote = s => {if (typeof s !== 'string' || !s || s.includes('\0')) throw Error('BAD_ARGUMENT'); return "'" + s.replace(/'/g, "'\\''") + "'";};
const args = ['python3','-I','-B',settings.step,'--root',settings.root,'--control',settings.control,'--event',settings.event,'--storage',settings.storage];
async function local(mode) {
  let r;
  try {r = await tools.exec_command({cmd: [...args,mode].map(quote).join(' '), max_output_tokens: 12000});} catch {return null;}
  if (r.exit_code !== 0 || r.session_id) return null;
  try { return JSON.parse(r.output); } catch { return null; }
}
function same(a,b) {return JSON.stringify(a)===JSON.stringify(b);}
// Verify and execute the same helper bytes. The caller supplies the selected manifest pin.
const profileLoader = [
  'import hashlib, sys',
  'from pathlib import Path',
  'p = Path(sys.argv[1]).resolve().parents[2] / "multi-agent-dev/scripts/model_profile.py"',
  'b = p.read_bytes()',
  'if hashlib.sha256(b).hexdigest() != sys.argv[2]: sys.exit(2)',
  'sys.argv = [str(p), *sys.argv[3:]]',
  'exec(compile(b, str(p), "exec"), {"__name__": "__main__", "__file__": str(p)})',
].join('\n');

async function modelArguments(check) {
  const pin = check.model_request_sha256;
  const selected = settings.profile;
  if (pin == null && selected == null) return {args: {}};
  if (typeof pin !== 'string' || !selected || selected.requestSHA256 !== pin) {
    return {reason: 'MODEL_REQUEST_BINDING_REQUIRED'};
  }
  const cmd = ['python3', '-I', '-B', '-c', profileLoader, settings.step, selected.scriptSHA256,
    'resolve', '--root', settings.root, '--request', selected.request, '--request-sha256', pin];
  let run, report;
  try {
    run = await tools.exec_command({cmd: cmd.map(quote).join(' '), max_output_tokens: 12000});
    if (run.session_id) return {reason: 'MODEL_PREPARATION_OUTCOME_UNKNOWN'};
    report = JSON.parse(run.output);
  } catch {
    return {reason: 'MODEL_PREPARATION_UNAVAILABLE'};
  }
  if (run.exit_code !== 0 || report.status !== 'PROFILE_PREPARED') {
    return {reason: report.reason || 'MODEL_PREPARATION_REFUSED'};
  }
  const body = report.body_ref, expectedBody = check.dispatch_ref, profileArgs = report.tool_arguments;
  if (report.request_sha256 !== pin || report.operation !== 'resume' || report.target?.role !== 'appointed'
    || !Object.keys(check.binding).every(k => report.binding?.[k] === check.binding[k])
    || body?.sha256 !== expectedBody?.sha256
    || body?.bytes !== expectedBody?.bytes || profileArgs?.threadId !== check.target.thread_id
    || profileArgs?.hostId !== check.target.host_id) {
    return {reason: 'MODEL_REQUEST_TARGET_OR_BODY_MISMATCH'};
  }
  const {model, thinking, prompt} = profileArgs;
  if (![model, thinking, prompt].every(x => typeof x === 'string' && x.length > 0)) {
    return {reason: 'MODEL_TOOL_ARGUMENTS_INVALID'};
  }
  return {args: {model, thinking}, prompt, audit: {
    model, thinking, policy_ref: report.policy_ref, catalog_ref: report.catalog_ref,
    request_sha256: pin, effective_model: 'unknown',
  }};
}

async function terminal(target, expectedTurn, failureReconciled) {
  let raw;
  try {raw = await tools.mcp__codex_app__read_thread({hostId:target.host_id,threadId:target.thread_id,turnLimit:1,includeOutputs:false,maxOutputCharsPerItem:800});} catch {return null;}
  if(raw.isError) return null;
  let doc;
  try {doc=JSON.parse(raw.content.find(x=>x.type==='text').text);} catch{return null;}
  const t=doc.thread, turn=doc.turns?.[0];
  if(t?.id!==target.thread_id || t?.hostId!==target.host_id || turn?.id!==expectedTurn || !['completed','failed'].includes(turn.status)) return null;
  if(!['idle','notLoaded'].includes(t.status?.type) || (t.status.activeFlags!==undefined && (!Array.isArray(t.status.activeFlags) || t.status.activeFlags.length))) return null;
  if((turn.status==='failed' || turn.error!=null) && !failureReconciled) return null;
  return {thread:target,turn_id:turn.id,status:turn.status};
}
const first=await local('check');
if(!first || !['REQUEST_ARCHITECT','RESUME_PM'].includes(first.action)) return stop('LOCAL_CHECK_DID_NOT_SELECT_DISPATCH',{local:first});
if(settings.nativeSendAuthorized!==true) return stop('NATIVE_TRIAL_NOT_ENABLED',{local:first});
if(settings.requireAtomicBusyAdmission===true) return stop('NATIVE_BUSY_SAFE_ADMISSION_UNSUPPORTED',{local:first});
if(!first.target || !first.observed_target_turn) return stop('NATIVE_IDENTITY_OBSERVATION_MISSING');
const profile = await modelArguments(first);
if (profile.reason) return stop(profile.reason);
const observed=await terminal(first.target,first.observed_target_turn,first.failure_reconciled);
if(!observed) return stop('TARGET_NOT_CONFIRMED_TERMINAL');
const claim=await local('claim');
if(!claim || claim.action!=='DISPATCH_INTENT_RESERVED' || claim.next_action!==first.action || !same(claim.target,first.target) || !same(claim.control_ref,first.control_ref) || !same(claim.event_ref,first.event_ref) || !same(claim.delivery,first.delivery) || claim.sender_turn_id!==first.sender_turn_id) return stop('CLAIM_NOT_CURRENT_OR_DUPLICATE',{local:claim});
// After a reservation, every unknown outcome keeps that original attempt. Never delete it.
const after=await terminal(first.target,first.observed_target_turn,first.failure_reconciled);
if(!same(observed,after)) return stop('TARGET_CHANGED_AFTER_CLAIM',{attempt_ref:claim.attempt_ref});
const final=await local('check');
if(!final || final.action!==first.action || !same(final.control_ref,claim.control_ref) || !same(final.event_ref,claim.event_ref) || !same(final.delivery,claim.delivery) || final.sender_turn_id!==claim.sender_turn_id) return stop('AUTHORITY_OR_INPUT_CHANGED_BEFORE_SEND',{attempt_ref:claim.attempt_ref});
const finalProfile = await modelArguments(final);
if (finalProfile.reason || !same(profile, finalProfile)
    || (finalProfile.prompt !== undefined && finalProfile.prompt !== claim.dispatch_message)) {
  return stop(finalProfile.reason || 'MODEL_REQUEST_CHANGED_BEFORE_SEND',{attempt_ref:claim.attempt_ref});
}
const coldResume = value => typeof value === 'string'
  && value.includes('cannot resume an unloaded multi-agent v2 sub-agent through its parent');
const attempted = {native_send_called:true,attempt_ref:claim.attempt_ref,delivery:claim.delivery,model_request:finalProfile.audit};
let sent;
try {
  sent=await tools.mcp__codex_app__send_message_to_thread({hostId:claim.target.host_id,threadId:claim.target.thread_id,prompt:claim.dispatch_message,...finalProfile.args});
} catch (error) {
  return {...attempted,state:coldResume(error?.message)?'ORIGINAL_ROLE_RESUME_REFUSED':'SEND_OUTCOME_UNKNOWN',
    next:'Preserve and reconcile this attempt through supported native records; no resend.'};
}
const responsePresent = Array.isArray(sent?.content);
const routeRefused = responsePresent && sent.isError && sent.content.some(item => coldResume(item?.text));
return {...attempted,state:routeRefused?'ORIGINAL_ROLE_RESUME_REFUSED':!responsePresent?'SEND_OUTCOME_UNKNOWN':sent.isError?'SEND_NOT_CONFIRMED':'SEND_RETURNED',
  native_return:sent,meaning:'Tool return only; observe exact admitted turn, current-task read, fixed result and PM disposition separately. No exactly-once or automatic wakeup claim.'};
