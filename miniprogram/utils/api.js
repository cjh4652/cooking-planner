const { ACCESS_TOKEN, getBaseUrl } = require("../config");

function request(path, options) {
  const opts = options || {};
  const method = opts.method || "GET";
  const maxAttempts = method === "GET" ? 3 : 1;
  let attempt = 0;
  return new Promise(function (resolve, reject) {
    const header = {
      "content-type": "application/json",
    };
    if (ACCESS_TOKEN) {
      header["X-Mealplan-Access"] = ACCESS_TOKEN;
    }

    function send() {
      attempt += 1;
      wx.request({
      url: getBaseUrl() + path,
      method: method,
      data: opts.data || {},
      timeout: opts.timeout || 25000,
      header: header,
      success: function (res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
          return;
        }
        const detail =
          res.data && (res.data.detail || res.data.message || res.data.error);
        const error = new Error(detail || "服务返回 " + res.statusCode);
        error.statusCode = res.statusCode;
        reject(error);
      },
      fail: function (err) {
        if (attempt < maxAttempts) {
          setTimeout(send, 350 * attempt);
          return;
        }
        const message =
          (err && err.errMsg) ||
          "连接失败，请确认电脑和手机在同一 Wi-Fi，且 8017 已启动";
        reject(new Error(message));
      },
    });
    }
    send();
  });
}

function friendlyError(error) {
  const raw = (error && (error.message || error.errMsg)) || "未知错误";
  if (/ECONNREFUSED|connect|timeout|request:fail/i.test(raw)) {
    return "连不上本机服务。请确认 8017 已启动，手机和电脑在同一 Wi-Fi。";
  }
  if (/合法域名|url not in domain list/i.test(raw)) {
    return "请在开发者工具「详情 → 本地设置」勾选“不校验合法域名”。";
  }
  return raw;
}

module.exports = {
  friendlyError,
  getBaseUrl,
  request,
};
