const DEFAULT_BASE_URL = "https://game-api.nat100.top";
const DEFAULT_WS_URL = "wss://game-ws.nat100.top";
const ACCESS_TOKEN = "35ce52471d0e4f5f9f783e858c4539463ab5ace2c0fd4f03b000ef43eecf819f";

function resolveBaseUrl(value) {
  if (!value) return DEFAULT_BASE_URL;
  const v = String(value).trim();
  if (!/^https?:\/\//i.test(v)) return DEFAULT_BASE_URL;
  if (/localhost|127\.0\.0\.1|0\.0\.0\.0/i.test(v)) return DEFAULT_BASE_URL;
  return v.replace(/\/+$/, "");
}

// 加这个别名，和 app.js 里的 getBaseUrl 对应
function getBaseUrl() {
  return resolveBaseUrl(wx.getStorageSync("base_url"));
}

module.exports = {
  ACCESS_TOKEN,
  DEFAULT_BASE_URL,
  DEFAULT_WS_URL,
  resolveBaseUrl,
  getBaseUrl,
};
