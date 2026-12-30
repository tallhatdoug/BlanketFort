// News from a room, as it happens.
//
// It has a connection of its own. A browser puts everything that carries the cookie on one
// connection, for all its tabs together, and the film is there too. Once it holds more film than it
// has got round to reading, it takes in nothing else either: no chat, no pause, for as long as the
// film stands still. Requests without the cookie never share a connection with those that have one
// (the Fetch standard says so), and the address says who is asking.

const SILENCE = 25000;           // the server says something at least every 10 seconds

// `address()` is where to listen. `on` has a function for each kind of news. `refused()` is called
// when the server will not have us at that address. It finds another one, or ends this.
export function createLive(address, on, refused) {
  let turn = 0;                  // goes up with every connection. Only the last one has a say
  let heard = 0;                 // when it last said something
  let tries = 0;                 // since then
  let timer = 0;
  let hangUp = () => {};
  let over = false;

  function tell(news) {
    const said = /^event: (\w+)\ndata: (.*)$/.exec(news);
    if (!said || !on[said[1]]) return;
    try { on[said[1]](JSON.parse(said[2])); } catch (problem) { setTimeout(() => { throw problem; }); }     // the rest still counts
  }

  async function hear(reader, mine) {
    const letters = new TextDecoder();
    let rest = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done || mine !== turn) return reader.cancel();
      heard = Date.now();
      tries = 0;
      const news = (rest + letters.decode(value, { stream: true })).split("\n\n");
      rest = news.pop();
      news.forEach(tell);
    }
  }

  async function listen() {
    if (over) return;
    clearTimeout(timer);
    hangUp();
    const mine = ++turn;
    const stop = window.AbortController && new AbortController();
    hangUp = () => { if (stop) stop.abort(); };
    heard = Date.now();
    const pause = Math.min(5000, 500 * 2 ** tries++);
    try {
      const answer = await fetch(address(), { credentials: "omit", cache: "no-store", signal: stop ? stop.signal : undefined });
      if (mine !== turn) return;
      if (answer.ok) await hear(answer.body.getReader(), mine);
      else if (answer.status < 429) await refused();
    } catch (lost) { /* then once more */ }
    if (mine === turn) timer = setTimeout(listen, pause);
  }

  // After a while without a word the line is dead, even if nobody noticed: the computer slept, or a
  // phone changed networks.
  const check = () => { if (turn && Date.now() - heard > SILENCE) listen(); };
  setInterval(check, 3000);
  document.addEventListener("visibilitychange", check);
  window.addEventListener("online", () => { if (tries) listen(); });

  return { listen, end() { over = true; turn += 1; clearTimeout(timer); hangUp(); } };
}
