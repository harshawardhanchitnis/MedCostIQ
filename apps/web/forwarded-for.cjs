// Preloaded by the production container (`node --require ./forwarded-for.cjs server.js`, see Dockerfile).
//
// Next.js proxies /api/v1/* to the API (next.config.ts rewrites) but only sets X-Forwarded-For when the request has
// none, so a client-supplied value reaches the API unchanged and looks like a real proxy hop. This makes the server
// behave like a standard reverse proxy instead: it appends the TCP peer it actually received the request from. The
// API then trusts exactly one hop (TRUSTED_PROXY_COUNT=1) and reads the right-most entry, which the client cannot
// forge. Anything the client put further left is ignored.
"use strict";

// eslint-disable-next-line @typescript-eslint/no-require-imports -- plain CommonJS preload, loaded with node --require
const http = require("node:http");

function appendPeer(req) {
  const peer = req.socket && req.socket.remoteAddress;
  if (!peer) return;
  const prior = req.headers["x-forwarded-for"];
  const joined = Array.isArray(prior) ? prior.join(", ") : prior;
  req.headers["x-forwarded-for"] = joined ? `${joined}, ${peer}` : peer;
}

const createServer = http.createServer;
http.createServer = function patchedCreateServer(...args) {
  const server = createServer.apply(this, args);
  server.prependListener("request", appendPeer);
  return server;
};

module.exports = { appendPeer };
