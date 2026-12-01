/* This page renders backend receipts and observations; it never predicts results. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const client = new URLSearchParams(location.search).get('client') === 'B' ? 'B' : 'A';
  const peer = client === 'A' ? 'B' : 'A';
  $('client').textContent = `Window ${client}`;
  $('peer').href = `/experiments.html?client=${peer}`;
  $('peer').textContent = `Open Window ${peer} ↗`;
  let latest = null;
  let online = false;
  let resetting = false;
  const policies = {
    baseline: 'Baseline: existing device manager. Individual toggles read first; room toggles use the protected cache. Desired state here is instrumentation of dispatched intent.',
    fresh: 'Fresh: each toggle reads its entire target set, then writes and confirms before the next conflicting command. Unknown room members prevent calculating the toggle.',
    desired: 'Desired: logical changes happen at acceptance. Each accepted target is written and verified in order. Failures retain intent; reconciliation explicitly retries ON/OFF. An unobserved wall switch cannot change desired state.',
    coalesce: 'Coalesce: freeze a pending batch, read its targets, apply logical commands in acceptance order, write only the final differences, then verify. Arrivals after dispatch wait for a later batch.'
  };
  const power = value => value === true ? 'ON' : value === false ? 'OFF' : 'unknown';
  const ms = value => Number.isFinite(value) ? `${value.toFixed(1)} ms` : '—';
  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    if (className) result.className = className;
    return result;
  }
  async function api(path, method = 'GET', payload) {
    const response = await fetch(`/api/experiments${path}`, {
      method, cache: 'no-store', headers: {'Content-Type': 'application/json', 'X-Bean-Client': `Window ${client}`},
      ...(payload === undefined ? {} : {body: JSON.stringify(payload)})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Request failed (${response.status})`);
    return data;
  }
  function report(error) { $('message').textContent = error.message; }
  function enable() {
    document.querySelectorAll('[data-action], #send-burst, #send-mixed, #export, #observe').forEach(button => { button.disabled = !online || resetting; });
    $('reset').disabled = !online || resetting || latest?.active > 0 || latest?.observing > 0;
    $('keep').disabled = !online || resetting || latest?.active > 0 || !latest?.commands.length;
    $('reconcile').disabled = !online || resetting || latest?.strategy !== 'desired';
    $('window').disabled = $('strategy').value !== 'coalesce';
  }
  async function changeDevice(id, values) {
    try { render(await api(`/devices/${id}`, 'PATCH', values)); $('message').textContent = ''; }
    catch (error) { report(error); }
  }
  function makeDevice(device) {
    const card = node('article', undefined, 'device');
    card.dataset.device = device.id;
    card.append(node('h3', `${device.id} · ${device.room}`));
    const states = node('dl');
    for (const [key, label] of [['physical', 'Simulated physical truth'], ['reported', 'Last reported'], ['desired', 'Desired']]) {
      const value = node('dd'); value.dataset.state = key;
      states.append(node('dt', label), value);
    }
    card.append(states, node('p', '', 'discrepancy'), node('p', '', 'note counts'));
    const switches = node('div', undefined, 'actions');
    for (const value of [true, false]) {
      const button = node('button', `External ${power(value)}`);
      button.onclick = async () => { try { render(await api(`/devices/${device.id}/external`, 'POST', {on: value})); } catch (error) { report(error); } };
      switches.append(button);
    }
    card.append(switches);
    const details = node('details'); details.append(node('summary', 'Latency and faults'));
    for (const [key, label] of [['read_ms', 'Read delay'], ['write_ms', 'Write delay'], ['confirm_ms', 'Confirmation delay']]) {
      const wrapper = node('label', `${label} (ms)`);
      const input = node('input'); input.type = 'number'; input.min = '0'; input.max = '5000'; input.step = '1'; input.value = device[key]; input.dataset.setting = key; input.setAttribute('aria-label', `${device.id} ${label}`);
      input.onchange = () => { if (input.reportValidity()) changeDevice(device.id, {[key]: Number(input.value)}); };
      wrapper.append(input); details.append(wrapper);
    }
    const label = node('label', ' Device online'); const checkbox = node('input'); checkbox.type = 'checkbox'; checkbox.checked = device.online; checkbox.dataset.setting = 'online'; checkbox.setAttribute('aria-label', `${device.id} online`);
    checkbox.onchange = () => changeDevice(device.id, {online: checkbox.checked}); label.prepend(checkbox); details.append(label);
    const faults = node('div', undefined, 'actions');
    for (const [key, title] of [['fail_writes', 'Fail next write'], ['fail_after_write', 'Lose next acknowledgement'], ['stale_reads', 'Stale next read']]) {
      const button = node('button', title); button.onclick = () => changeDevice(device.id, {[key]: 1}); faults.append(button);
    }
    details.append(faults); card.append(details); return card;
  }
  function render(state) {
    if (latest && (state.started_at < latest.started_at || (state.started_at === latest.started_at && state.now < latest.now))) return;
    if (!latest || state.started_at !== latest.started_at) {
      $('strategy').value = state.strategy; $('window').value = String(state.window_ms);
    }
    latest = state; online = true;
    $('connection').textContent = 'Connected · shared simulator · all timings measured by the backend';
    $('current').textContent = `Running: ${state.strategy}${state.strategy === 'coalesce' ? ` · ${state.window_ms} ms window` : ''}`;
    $('policy').textContent = policies[state.strategy];
    for (const device of state.devices) {
      let card = document.querySelector(`[data-device="${device.id}"]`);
      if (!card) { card = makeDevice(device); $('devices').append(card); }
      for (const key of ['physical', 'reported', 'desired']) card.querySelector(`[data-state="${key}"]`).textContent = power(device[key]) + (key === 'reported' && !device.reported_online ? ' · offline' : '');
      card.querySelector('.discrepancy').textContent = device.needs_reconcile ? 'Unresolved command · intent retained' : device.physical !== device.desired ? 'Physical truth differs from intent' : 'Physical truth matches intent';
      card.querySelector('.discrepancy').classList.toggle('matched', !device.needs_reconcile && device.physical === device.desired);
      card.querySelector('.counts').textContent = `${device.reads} reads (${device.confirmation_reads} confirmations) · ${device.applied_writes}/${device.write_attempts} writes applied/attempted`;
      for (const input of card.querySelectorAll('[data-setting]')) {
        if (document.activeElement === input) continue;
        if (input.type === 'checkbox') input.checked = device.online;
        else input.value = device[input.dataset.setting];
      }
    }
    const queued = state.commands.filter(command => command.status === 'queued').length;
    const running = state.commands.filter(command => command.status === 'running').length;
    const coalesced = state.commands.filter(command => command.status === 'coalesced').length;
    const latency = state.commands.length ? Math.max(...state.commands.map(command => command.acceptance_ms)) : null;
    const completed = state.commands.filter(command => Number.isFinite(command.completion_ms));
    const completion = completed.length ? Math.max(...completed.map(command => command.completion_ms)) : null;
    const values = [['reads', 'Physical reads', state.metrics.reads], ['confirmations', 'Included confirmation reads', state.metrics.confirmation_reads], ['writes', 'Applied / attempted writes', `${state.metrics.applied_writes} / ${state.metrics.write_attempts}`], ['pending', 'Pending / in flight', `${queued} / ${running}`], ['coalesced', 'Coalesced commands', coalesced], ['acceptance', 'Max server acceptance', ms(latency)], ['completion', 'Max command completion', ms(completion)], ['convergence', 'Last verified convergence', ms(state.metrics.confirmed_convergence_ms)]];
    $('metrics').replaceChildren(...values.map(([id, label, value]) => { const item = node('div'); item.dataset.metric = id; item.append(node('span', label), node('strong', String(value))); return item; }));
    $('activity').textContent = `${state.commands.length} accepted · ${queued} pending · ${running} in flight · ${coalesced} coalesced`;
    const expanded = new Set([...$('history').querySelectorAll('tr:has(details[open])')].map(row => row.dataset.commandId));
    $('history').replaceChildren(...state.commands.map(command => {
      const row = node('tr'); row.dataset.commandId = command.id; row.dataset.status = command.status;
      const source = node('td', `#${command.sequence}`); source.append(node('small', command.source));
      const action = node('td', `${command.action.toUpperCase()} ${command.room_toggle ? 'room ' : ''}${command.device_ids.join(', ')}`);
      const logical = node('td', command.device_ids.map(id => `${id}: ${power(command.logical_before[id])} → ${power(command.logical_after[id])}`).join('\n'));
      const status = node('td', command.status); status.append(node('small', command.physical_execution + (command.batch_id ? ` · ${command.batch_id.slice(0, 6)}` : '')));
      if (command.error || command.results.length) { const details = node('details'); details.open = expanded.has(command.id); details.append(node('summary', 'Outcome'), node('pre', JSON.stringify(command.error || command.results, null, 2))); status.append(details); }
      row.append(source, action, logical, status, node('td', ms((command.accepted_at - state.started_at) * 1000)), node('td', ms(command.acceptance_ms)), node('td', ms(command.completion_ms)));
      return row;
    }));
    $('batches').replaceChildren(...state.batches.map(batch => {
      const result = node('div', undefined, 'batch'); result.append(node('strong', `${batch.id.slice(0, 6)} · ${batch.status} · ${batch.writes} dispatched writes`), node('p', `Commands ${batch.commands.map(sequence => `#${sequence}`).join(', ')} · ${JSON.stringify(batch.initial)} → ${JSON.stringify(batch.final)}`)); return result;
    }));
    if (!state.batches.length) $('batches').textContent = 'No physical batches. Baseline, fresh and desired execute each command individually.';
    enable();
  }
  async function send(actions) {
    const target = $('target').value;
    const fields = target.startsWith('room:') ? {room: target.slice(5)} : {device_ids: [target]};
    $('message').textContent = '';
    const results = await Promise.allSettled(actions.map(async action => {
      const started = performance.now();
      const receipt = await api('/commands', 'POST', {...fields, action});
      return {receipt, roundtrip: performance.now() - started};
    }));
    const accepted = results.filter(result => result.status === 'fulfilled').map(result => result.value);
    const failed = results.filter(result => result.status === 'rejected');
    $('receipt').textContent = `${accepted.length}/${actions.length} accepted from Window ${client}. ${accepted.length ? `Server sequence: ${accepted.map(item => item.receipt.sequence).sort((a, b) => a - b).join(', ')}. Max receipt round trip: ${ms(Math.max(...accepted.map(item => item.roundtrip)))}.` : ''}`;
    $('receipt').dataset.commandIds = JSON.stringify(accepted.map(item => item.receipt.id));
    if (failed.length) report(failed[0].reason);
    try { render(await api('/state')); } catch (error) { report(error); }
  }
  document.querySelectorAll('[data-action]').forEach(button => { button.onclick = () => send([button.dataset.action]); });
  $('send-burst').onclick = () => send(Array(Number($('burst').value)).fill('toggle'));
  $('mixed-form').onsubmit = event => {
    event.preventDefault(); const actions = $('mixed').value.toLowerCase().split(',').map(action => action.trim());
    if (actions.length > 100 || actions.some(action => !['on', 'off', 'toggle'].includes(action))) { report(new Error('Enter 1–100 comma-separated ON, OFF or TOGGLE commands.')); return; }
    send(actions);
  };
  $('strategy').onchange = enable;
  $('reset').onclick = async () => {
    resetting = true; enable();
    try { render(await api('/reset', 'POST', {strategy: $('strategy').value, window_ms: $('strategy').value === 'coalesce' ? Number($('window').value) : 0})); $('message').textContent = ''; $('receipt').textContent = 'No requests from this window yet.'; }
    catch (error) { report(error); }
    finally { resetting = false; enable(); }
  };
  $('observe').onclick = async () => { try { render(await api('/observe', 'POST')); } catch (error) { report(error); } };
  $('reconcile').onclick = async () => { try { const receipts = await api('/reconcile', 'POST'); $('receipt').textContent = `${receipts.length} reconciliation requests accepted.`; } catch (error) { report(error); } };
  $('export').onclick = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(latest, null, 2)], {type: 'application/json'}));
    const link = node('a'); link.href = url; link.download = `bean-simulation-${latest.strategy}-${latest.window_ms}ms.json`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  $('keep').onclick = () => {
    const row = node('tr');
    const groups = [];
    for (const command of latest.commands) {
      const label = `${command.action}(${command.room_toggle ? 'room: ' : ''}${command.device_ids.join('+')})`;
      const previous = groups[groups.length - 1];
      if (previous?.label === label) previous.count += 1;
      else groups.push({label, count: 1});
    }
    const sequence = groups.map(group => group.label + (group.count > 1 ? ` × ${group.count}` : '')).join(' → ');
    row.append(node('td', `${latest.strategy} / ${latest.window_ms} ms`), node('td', sequence), node('td', latest.devices.map(device => `${device.id}: ${device.read_ms}/${device.write_ms}/${device.confirm_ms} ms`).join('; ')), node('td', `${latest.metrics.reads} / ${latest.metrics.applied_writes}`), node('td', ms(latest.metrics.confirmed_convergence_ms)));
    $('comparison-rows').append(row); $('comparisons').open = true;
    if ($('comparison-rows').children.length > 12) $('comparison-rows').firstElementChild.remove();
  };
  async function poll() {
    try { render(await api('/state')); }
    catch (error) { online = false; $('connection').textContent = 'Simulator unavailable. Run evaluation.demo and reconnect.'; enable(); }
    setTimeout(poll, 250);
  }
  poll();
})();
