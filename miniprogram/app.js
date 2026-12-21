const {
  DEFAULT_BASE_URL,
  DEFAULT_WS_URL,
  getBaseUrl,
} = require("./config");
const CACHE_KEY = "mealplan_base_url";
const CACHE_VER = "v4";

// socket.io 劫持
const oldIo = io;
io = function(url, opts) {
  console.log("【io原始地址】", url);
  const newUrl = DEFAULT_WS_URL;
  console.log("【io替换地址】", newUrl);
  return oldIo(newUrl, opts);
};

App({
  globalData: {
    baseUrl: getBaseUrl(),
    people: 4,
    portion: "large",
  },
});


