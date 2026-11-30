/* A presentation client for the ordinary command API; no scheduler shortcuts. */
(function (root) {
  "use strict";

  class MacroStopped extends Error {}

  async function runMacro({ api, deviceIds, burst = false, signal, onUpdate = () => {},
    now = () => performance.now(), pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) }) {
    if (deviceIds.length !== 2 || new Set(deviceIds).size !== 2) throw new Error("Choose two different devices.");
    const [first, second] = deviceIds;
    const records = new Map();
    const original = new Map();
    const report = { status: "running", stages: [], metrics: {}, restored: false, commands: [], error: null };
    let uncertainSubmission = false;
    let cleaning = false;
    let stageName = "Connection check";

    const stopped = () => { if (!cleaning && signal?.aborted) throw new MacroStopped("Demo stopped."); };
    const remember = (record) => {
      records.set(record.id, record);
      onUpdate({ type: "command", record, stage: stageName });
      return record;
    };
    async function submit(ids, action) {
      stopped();
      try {
        return remember(await api("POST", "/api/commands", { device_ids: ids, action }));
      } catch (error) {
        // An HTTP rejection means no acceptance; a lost response might hide an ID.
        if (!error.status) uncertainSubmission = true;
        throw error;
      }
    }
    async function wait(recordsToWait, allowFailure = false) {
      const deadline = now() + 65000;
      const ids = recordsToWait.map((record) => record.id);
      while (ids.some((id) => ["queued", "running"].includes(records.get(id).status))) {
        stopped();
        if (now() > deadline) throw new Error("Commands are still draining. Check their status before rerunning.");
        for (const id of ids) {
          if (["queued", "running"].includes(records.get(id).status)) remember(await api("GET", `/api/commands/${id}`));
        }
        if (ids.some((id) => ["queued", "running"].includes(records.get(id).status))) await pause(60);
      }
      if (!allowFailure && ids.some((id) => records.get(id).status !== "completed")) {
        throw new Error("A device command failed or was cancelled. Inspect its outcome below.");
      }
    }
    async function setAll(action) { await wait([await submit(deviceIds, action)]); }
    async function verify(expected) {
      const states = await api("GET", "/api/devices");
      onUpdate({ type: "states", states });
      for (const [id, on] of expected) {
        const actual = states.find((state) => state.id === id);
        if (!actual?.online || actual.on !== on) throw new Error("Observed state differs from the expected result. Other controls or a connection failure may have interfered.");
      }
    }
    async function stage(name, description, operation, expected, metric) {
      stopped();
      stageName = name;
      const entry = { name, description, status: "running" };
      report.stages.push(entry);
      onUpdate({ type: "stage", entry });
      try {
        await setAll("off");
        const start = now();
        await operation();
        entry.elapsed_ms = now() - start;
        await verify(expected);
        entry.status = "passed";
        if (metric) report.metrics[metric] = entry.elapsed_ms;
      } catch (error) {
        entry.status = error instanceof MacroStopped ? "stopped" : "failed";
        throw error;
      } finally { onUpdate({ type: "stage", entry }); }
    }
    try {
      for (const id of deviceIds) {
        stopped();
        const state = await api("POST", `/api/devices/${encodeURIComponent(id)}/check`);
        if (!state.online || typeof state.on !== "boolean" || !state.capabilities.includes("switch")) {
          throw new Error("Both selected devices must be connected and support power control.");
        }
        original.set(id, state.on);
      }
      await stage("Serial baseline", "Turn on the first device, wait, then turn on the second.", async () => {
        await wait([await submit([first], "on")]);
        await wait([await submit([second], "on")]);
      }, [[first, true], [second, true]], "serial_ms");
      await stage("Independent commands", "Accept both ON commands before waiting; both devices can run together.", async () => {
        const one = await submit([first], "on");
        const two = await submit([second], "on");
        await wait([one, two]);
      }, [[first, true], [second, true]], "concurrent_ms");
      await stage("Overlapping commands", "Group ON, then first device OFF. The later conflicting command must win.", async () => {
        const group = await submit(deviceIds, "on");
        const individual = await submit([first], "off");
        if (group.sequence >= individual.sequence) throw new Error("Acceptance order was not preserved.");
        await wait([group, individual]);
      }, [[first, false], [second, true]]);
      await stage("Two group toggles", "Starting OFF, accept two toggles for both devices. Both must finish OFF.", async () => {
        const one = await submit(deviceIds, "toggle");
        const two = await submit(deviceIds, "toggle");
        await wait([one, two]);
      }, [[first, false], [second, false]]);
      if (burst) await stage("Ten-command burst", "Ten accepted toggles on the first device must leave it OFF.", async () => {
        const accepted = [];
        for (let count = 0; count < 10; count += 1) accepted.push(await submit([first], "toggle"));
        await wait(accepted);
      }, [[first, false], [second, false]]);
      report.status = "passed";
    } catch (error) {
      report.status = error instanceof MacroStopped ? "stopped" : "failed";
      report.error = uncertainSubmission ? "A submission response was lost. Its outcome is unknown; check the lights and command status before rerunning." : error.message;
    } finally {
      cleaning = true;
      stageName = "Restore initial state";
      onUpdate({ type: "cleanup" });
      try {
        const pending = [...records.values()].filter((record) => ["queued", "running"].includes(record.status));
        if (report.status !== "passed") {
          for (const record of pending) await api("DELETE", `/api/commands/${record.id}`);
        }
        await wait(pending, true); // Never restore over an accepted command still running.
        if (uncertainSubmission) throw new Error("Restoration skipped because a command receipt is missing.");
        // No writes before both checks succeed; no restoration needed in that case.
        if (original.size === 2 && records.size) {
          const restore = [];
          for (const [id, on] of original) restore.push(await submit([id], on ? "on" : "off"));
          await wait(restore);
          await verify(original);
          report.restored = true;
        }
      } catch (error) {
        report.status = "failed";
        report.error = `${report.error ? report.error + " " : ""}Restoration could not be confirmed. Check device state before rerunning.`;
      }
      report.commands = [...records.values()];
      onUpdate({ type: "finished", report });
    }
    return report;
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { runMacro };
  else root.BeanDemoMacro = { runMacro };
})(typeof globalThis !== "undefined" ? globalThis : this);
