/* Start both HTTP submissions before observing either receipt. */
(function (root) {
  "use strict";
  async function submit(api, room, competingAction) {
    if (!room || !["off", "toggle"].includes(competingAction)) throw new Error("Choose a room and OFF or TOGGLE.");
    return Promise.allSettled(["on", competingAction].map((action) =>
      Promise.resolve().then(() => api("POST", "/api/commands", { room, action }))
    ));
  }
  if (typeof module !== "undefined" && module.exports) module.exports = { submit };
  else root.BeanRoomConflict = { submit };
})(typeof globalThis !== "undefined" ? globalThis : this);
