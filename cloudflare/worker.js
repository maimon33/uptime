export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    url.hostname = env.ORIGIN_HOST;
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.set("X-Origin-Secret", env.ORIGIN_SECRET);
    return fetch(url, { method: request.method, headers, body: request.body, redirect: "manual" });
  },
};
