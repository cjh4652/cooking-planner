const api = require("../../utils/api");
const fmt = require("../../utils/format");
const { saveBaseUrl } = require("../../config");

const PORTIONS = [
  { key: "standard", label: "标准" },
  { key: "large", label: "大份" },
  { key: "hearty", label: "管饱" },
];

Page({
  data: {
    loading: true,
    randomLoading: false,
    error: "",
    dishes: [],
    hasMore: false,
    categories: [],
    query: "",
    category: "",
    people: 4,
    portion: "large",
    peopleOptions: [2, 4, 6],
    portions: PORTIONS,
    count: 0,
    featured: null,
    baseUrl: "",
  },

  onLoad: function () {
    const app = getApp();
    this.setData({
      people: app.globalData.people || 4,
      portion: app.globalData.portion || "large",
      baseUrl: api.getBaseUrl(),
    });
    this.loadLibrary();
    this.pickDish(true);
  },

  onPullDownRefresh: function () {
    const page = this;
    Promise.all([page.loadLibrary(), page.pickDish(true)]).finally(function () {
      wx.stopPullDownRefresh();
    });
  },

  onQueryInput: function (event) {
    this.setData({ query: event.detail.value });
  },

  onSearch: function () {
    this.loadLibrary();
  },

  onReachBottom: function () {
    this.loadMore();
  },

  chooseCategory: function (event) {
    const value = event.currentTarget.dataset.value || "";
    this.setData({ category: value }, this.loadLibrary);
  },

  choosePeople: function (event) {
    const people = Number(event.currentTarget.dataset.value);
    this.setData({ people: people }, this.loadLibrary);
  },

  choosePortion: function (event) {
    const portion = event.currentTarget.dataset.value;
    getApp().globalData.portion = portion;
    this.setData({ portion: portion }, this.loadLibrary);
  },

  loadLibrary: function () {
    const page = this;
    page.setData({ loading: true, error: "" });
    return api
      .request("/api/library", {
        data: {
          q: page.data.query,
          category: page.data.category,
          people: page.data.people,
          portion: page.data.portion,
        },
      })
      .then(function (data) {
        const dishes = (data.dishes || []).map(function (dish) {
          dish.costText = fmt.money(dish.cost);
          dish.savedText = fmt.money(dish.saved);
          return dish;
        });
        page._allDishes = dishes;
        page.setData({
          loading: false,
          dishes: dishes.slice(0, 24),
          hasMore: dishes.length > 24,
          categories: data.categories || [],
          count: data.count || dishes.length,
          error: "",
        });
      })
      .catch(function (error) {
        page.setData({
          loading: false,
          error: api.friendlyError(error),
        });
      });
  },

  loadMore: function () {
    if (!this._allDishes || !this.data.hasMore) return;
    const nextCount = this.data.dishes.length + 24;
    this.setData({
      dishes: this._allDishes.slice(0, nextCount),
      hasMore: nextCount < this._allDishes.length,
    });
  },

  pickDish: function (quiet) {
    const page = this;
    if (!quiet) page.setData({ randomLoading: true });
    return api
      .request("/api/random", {
        data: {
          q: page.data.query,
          category: page.data.category,
          people: page.data.people,
          portion: page.data.portion,
          seed: Math.floor(Date.now() / 1000),
        },
      })
      .then(function (data) {
        const dish = data.dish;
        dish.costText = fmt.money(dish.cost);
        dish.savedText = fmt.money(dish.saved);
        page.setData({ featured: dish, randomLoading: false });
      })
      .catch(function (error) {
        page.setData({
          randomLoading: false,
          error: page.data.error || api.friendlyError(error),
        });
      });
  },

  openFeatured: function () {
    if (!this.data.featured) return;
    this.openDishById(this.data.featured.id);
  },

  openDish: function (event) {
    this.openDishById(event.currentTarget.dataset.id);
  },

  openDishById: function (id) {
    wx.navigateTo({
      url:
        "/pages/detail/index?id=" +
        encodeURIComponent(id) +
        "&people=" +
        this.data.people +
        "&portion=" +
        this.data.portion,
    });
  },

  openMenu: function () {
    wx.switchTab({ url: "/pages/menu/index" });
  },

  editServer: function () {
    const page = this;
    wx.showModal({
      title: "本机服务地址",
      editable: true,
      placeholderText: "http://192.168.x.x:8017",
      content: page.data.baseUrl,
      confirmText: "连接",
      success: function (res) {
        if (!res.confirm) return;
        const value = (res.content || "").trim().replace(/\/+$/, "");
        if (!/^https?:\/\//i.test(value)) {
          wx.showToast({ title: "地址要以 http:// 开头", icon: "none" });
          return;
        }
        const savedValue = saveBaseUrl(value);
        getApp().globalData.baseUrl = savedValue;
        page.setData(
          {
            baseUrl: savedValue,
            error: "",
          },
          function () {
            page.loadLibrary();
            page.pickDish(true);
          }
        );
      },
    });
  },
});
