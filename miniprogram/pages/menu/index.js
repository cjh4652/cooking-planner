const api = require("../../utils/api");
const fmt = require("../../utils/format");

const DAYS = [
  { n: 1, label: "周一", short: "一" },
  { n: 2, label: "周二", short: "二" },
  { n: 3, label: "周三", short: "三" },
  { n: 4, label: "周四", short: "四" },
  { n: 5, label: "周五", short: "五" },
  { n: 6, label: "周六", short: "六" },
  { n: 7, label: "周日", short: "日" },
];

Page({
  data: {
    loading: true,
    generating: false,
    error: "",
    state: null,
    days: DAYS,
    dayGroups: [],
    costText: "0",
    budgetText: "0",
    budgetUsed: 0,
    allergenText: "无",
    roundCount: 0,
    lastViolations: 0,
  },

  onShow: function () {
    this.loadState();
  },

  onPullDownRefresh: function () {
    const page = this;
    page.loadState().finally(function () {
      wx.stopPullDownRefresh();
    });
  },

  loadState: function () {
    const page = this;
    page.setData({ loading: !page.data.state, error: "" });
    return api
      .request("/api/state")
      .then(function (state) {
        page.applyState(state);
      })
      .catch(function (error) {
        if (error.statusCode === 404) {
          page.setData({ loading: false, state: null, error: "" });
          return;
        }
        page.setData({ loading: false, error: api.friendlyError(error) });
      });
  },

  applyState: function (state) {
    const byDay = {};
    (state.menu || []).forEach(function (meal) {
      if (!byDay[meal.day]) byDay[meal.day] = [];
      byDay[meal.day].push(meal);
    });
    const groups = DAYS.map(function (day) {
      const meals = (byDay[day.n] || []).sort(function (a, b) {
        const order = { 早: 0, 午: 1, 晚: 2 };
        return (order[a.slot] || 0) - (order[b.slot] || 0);
      });
      return Object.assign({}, day, { meals: meals });
    });
    const rounds = state.rounds || [];
    const last = rounds[rounds.length - 1] || { violations: [] };
    const constraints = state.constraints || {};
    const budget = Number(constraints.weekly_budget || 0);
    const cost = Number(state.cost || 0);
    this.setData({
      loading: false,
      error: "",
      state: state,
      dayGroups: groups,
      costText: fmt.money(state.cost),
      budgetText: fmt.money(budget),
      budgetUsed: budget > 0 ? Math.min(100, Math.round((cost / budget) * 100)) : 0,
      allergenText: (constraints.forbidden_allergens || []).join("、") || "无",
      roundCount: rounds.length,
      lastViolations: (last.violations || []).length,
    });
  },

  generate: function () {
    const page = this;
    if (page.data.generating) return;
    const seed = page.data.state
      ? (Number(page.data.state.seed || 42) + 1) % 100000
      : 42;
    page.setData({ generating: true, error: "" });
    wx.showLoading({ title: page.data.state ? "重新编排" : "正在排菜", mask: true });
    api
      .request("/api/plan", {
        method: "POST",
        data: { seed: seed },
        timeout: 45000,
      })
      .then(function (state) {
        page.applyState(state);
      })
      .catch(function (error) {
        page.setData({ error: api.friendlyError(error) });
      })
      .finally(function () {
        wx.hideLoading();
        page.setData({ generating: false });
      });
  },

  openDish: function (event) {
    const ds = event.currentTarget.dataset;
    wx.navigateTo({
      url:
        "/pages/detail/index?id=" +
        encodeURIComponent(ds.id) +
        "&people=" +
        (ds.people || 4) +
        "&portion=" +
        (ds.portion || "standard"),
    });
  },

  goShopping: function () {
    wx.switchTab({ url: "/pages/shopping/index" });
  },
});
