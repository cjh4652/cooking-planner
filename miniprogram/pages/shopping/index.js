const api = require("../../utils/api");
const fmt = require("../../utils/format");

Page({
  data: {
    loading: true,
    error: "",
    state: null,
    items: [],
    checkedCount: 0,
    totalText: "0",
    takeoutText: "0",
    savedText: "0",
  },

  onShow: function () {
    this.loadShopping();
  },

  onPullDownRefresh: function () {
    const page = this;
    page.loadShopping().finally(function () {
      wx.stopPullDownRefresh();
    });
  },

  loadShopping: function () {
    const page = this;
    page.setData({ loading: !page.data.state, error: "" });
    return api
      .request("/api/state")
      .then(function (state) {
        const names = {};
        (state.menu || []).forEach(function (meal) {
          names[meal.recipe_id] = meal.name;
        });
        let total = 0;
        const items = (state.shopping || []).map(function (line, index) {
          total += Number(line.cost || 0);
          const key =
            "mealplan:shop:" + state.plan_id + ":" + encodeURIComponent(line.name);
          return {
            index: index,
            name: line.name,
            qtyText: fmt.quantity(line.qty),
            unit: line.unit,
            costText: fmt.money(line.cost),
            sources: (line.source_dishes || [])
              .map(function (id) {
                return names[id] || id;
              })
              .join("、"),
            checked: wx.getStorageSync(key) === true,
            storageKey: key,
          };
        });
        const takeout = Number(state.takeout || 0);
        page.setData({
          loading: false,
          error: "",
          state: state,
          items: items,
          checkedCount: items.filter(function (item) {
            return item.checked;
          }).length,
          totalText: fmt.money(total),
          takeoutText: fmt.money(takeout),
          savedText: fmt.money(Math.max(0, takeout - total)),
        });
      })
      .catch(function (error) {
        if (error.statusCode === 404) {
          page.setData({ loading: false, state: null, items: [], error: "" });
          return;
        }
        page.setData({ loading: false, error: api.friendlyError(error) });
      });
  },

  toggleItem: function (event) {
    const index = Number(event.currentTarget.dataset.index);
    const items = this.data.items.slice();
    const item = Object.assign({}, items[index]);
    item.checked = !item.checked;
    items[index] = item;
    wx.setStorageSync(item.storageKey, item.checked);
    this.setData({
      items: items,
      checkedCount: items.filter(function (row) {
        return row.checked;
      }).length,
    });
  },

  copyList: function () {
    if (!this.data.items.length) return;
    const text = this.data.items
      .map(function (item) {
        return (
          (item.checked ? "☑ " : "☐ ") +
          item.name +
          " " +
          item.qtyText +
          item.unit +
          "  ¥" +
          item.costText
        );
      })
      .join("\n");
    wx.setClipboardData({
      data: "本周采购清单\n" + text,
      success: function () {
        wx.showToast({ title: "清单已复制", icon: "success" });
      },
    });
  },

  openMenu: function () {
    wx.switchTab({ url: "/pages/menu/index" });
  },
});
