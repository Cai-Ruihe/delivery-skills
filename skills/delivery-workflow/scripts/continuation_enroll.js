// Execute only at an explicitly authorized coverage boundary. No background worker.
const quote = value => {
  if (typeof value !== 'string' || !value || value.includes('\0')) throw Error('INVALID_ARGUMENT');
  return "'" + value.replace(/'/g, "'\\''") + "'";
};
const prefix = ['python3', '-I', '-B', settings.step, '--root', settings.root,
  '--control', settings.control, '--expected', settings.expected];
async function local(mode, native) {
  const args = [...prefix];
  if (native !== undefined) args.push('--native-json', JSON.stringify(native));
  args.push(mode);
  const result = await tools.exec_command({cmd: args.map(quote).join(' '), max_output_tokens: 6000});
  if (result.session_id) throw Error('LOCAL_RESULT_UNKNOWN');
  const body = JSON.parse(result.output);
  return {code: result.exit_code, body};
}
const checked = await local('check');
if (settings.nativeAuthorized !== true) return {status:'NATIVE_NOT_AUTHORIZED', check:checked.body, native_calls:0};
const cleanup = checked.body.status === 'CLEANUP_REQUIRED';
if (!cleanup && checked.body.status !== 'ELIGIBLE_NOT_ATTEMPTED') {
  return {status:checked.body.status, check:checked.body, native_calls:0};
}
const claimed = await local(cleanup ? 'claim-cleanup' : 'claim');
if (claimed.code !== 0) return {status:'RECONCILE_ORIGINAL', local:claimed.body, native_calls:0};
const expectedStatus = cleanup ? 'CLEANUP_INTENT_RESERVED' : 'REGISTRATION_INTENT_RESERVED';
if (claimed.body.status !== expectedStatus) return {status:'CLAIM_UNVERIFIED', native_calls:0};
if (!cleanup) {
  const current = await local('authorize-create');
  if (current.code !== 0 || current.body.status !== 'INTENT_STILL_WITHIN_AUTHORITY'
      || !['path','bytes','sha256'].every(key => current.body.attempt_ref?.[key] === claimed.body.attempt_ref?.[key])) {
    return {status:'AUTHORITY_CHANGED_BEFORE_CREATE',native_calls:0,local:current.body};
  }
}
let raw;
try {
  raw = await tools.mcp__codex_app__automation_update(cleanup ?
    {mode:'delete',id:claimed.body.job_id} : claimed.body.arguments);
} catch (error) {
  raw = {isError:true, content:[{type:'text',text:String(error?.message || error)}]};
}
if (cleanup) {
  let viewed;
  try { viewed = await tools.mcp__codex_app__automation_update({mode:'view',id:claimed.body.job_id}); }
  catch (error) { viewed = {isError:true,content:[{type:'text',text:String(error?.message || error)}]}; }
  const stored = await local('record-cleanup',{delete_result:raw,view_result:viewed});
  return {status:stored.body.status, result:stored.body, native_calls:2, native_result:raw};
}
const stored = await local('record-create',raw);
if (stored.code !== 0) return {status:'REGISTRATION_OUTCOME_UNKNOWN',native_calls:1,native_result:raw,local:stored.body};
const after = await local('check');
if (!after.body.job_id) return {status:after.body.status,native_calls:1,native_result:raw,local:after.body};
let view;
try {
  view = await tools.mcp__codex_app__automation_update({mode:'view',id:after.body.job_id});
} catch (error) {
  view = {isError:true,content:[{type:'text',text:String(error?.message || error)}]};
}
const viewStored = await local('record-view',view);
if (viewStored.code !== 0) return {status:'READBACK_UNVERIFIED',native_calls:2,local:viewStored.body};
const config = await local('snapshot-config');
if (config.code !== 0) return {status:'READBACK_UNVERIFIED',native_calls:2,local:config.body};
const verified = await local('verify');
return {status:verified.body.status, result:verified.body, native_calls:2,
  limitation:'Configuration readback only. Native events, busy admission, reading and product progress remain separate.'};
