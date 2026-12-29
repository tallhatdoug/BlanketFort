// Sending the picture to a TV: Apple TV and AirPlay from Safari, Chromecast from Chrome. The browser
// finds the TVs and talks to them, so nothing is loaded from Apple or Google. The TV gets the
// film straight from the server, and this page stays its remote control.

export function createTV(video, button, { changed, none }) {
  let there = false;
  let on = false;
  let awake = null;

  function draw(nowOn) {
    const before = on;
    on = nowOn;
    button.hidden = !there && !on;
    button.setAttribute("aria-pressed", String(on));
    if (on === before) return;
    stayAwake();
    changed();
  }

  // A phone that falls asleep would stop passing on play and pause.
  async function stayAwake() {
    try {
      if (on && !awake && !document.hidden) {
        awake = await navigator.wakeLock.request("screen");
        awake.addEventListener("release", () => { awake = null; });
      } else if (!on && awake) await awake.release();
    } catch (refused) { /* then the person has to keep it awake */ }
  }
  document.addEventListener("visibilitychange", stayAwake);

  if (video.webkitShowPlaybackTargetPicker) {
    video.addEventListener("webkitplaybacktargetavailabilitychanged", (event) => {
      there = event.availability === "available";
      draw(on);
    });
    video.addEventListener("webkitcurrentplaybacktargetiswirelesschanged",
      () => draw(Boolean(video.webkitCurrentPlaybackTargetIsWireless)));
    button.onclick = () => video.webkitShowPlaybackTargetPicker();
  } else if (video.remote && video.remote.prompt) {
    const see = (found) => { there = found; draw(on); };
    video.remote.watchAvailability(see).catch(() => see(true));       // it can only look when asked
    video.remote.addEventListener("connect", () => draw(true));
    video.remote.addEventListener("disconnect", () => draw(false));
    button.onclick = () => video.remote.prompt().catch((problem) => {
      if (problem.name === "NotFoundError" || problem.name === "NotSupportedError") none();
    });
  }

  return { get on() { return on; } };
}
