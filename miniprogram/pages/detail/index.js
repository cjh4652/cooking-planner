const api = require("../../utils/api");
const fmt = require("../../utils/format");

Page({
  data: {
    loading: true,
    error: "",
    dish: null,
    people: 4,
    portion: "large",
    peopleOptions: [2, 4, 6, 8],
    portions: [
      { key: "standard", label: "标准" },
      { key: "large", label: "大份" },
      { key: "hearty", label: "管饱" },
    ],
    costText: "0",
    takeoutText: "0",
    savedText: "0",
    difficultyText: "",
  },

  onLoad: function (options) {
    const people = Number(options.people || 4);
    const peopleOptions = [2, 4, 6, 8];
    if (peopleOptions.indexOf(people) === -1) peopleOptions.push(people);
    peopleOptions.sort(function (a, b) {
      return a - b;
    });
    this.setData({
      id: decodeURIComponent(options.id || ""),
      people: people,
      peopleOptions: peopleOptions,
      portion: options.portion || "large",
    });
    this.loadDish();
  },

  loadDish: function () {
    const page = this;
    page.setData({ loading: true, error: "" });
    return api
      .request("/api/dish/" + encodeURIComponent(page.data.id), {
        data: {
          people: page.data.people,
          portion: page.data.portion,
        },
      })
      .then(function (dish) {
        dish.ingredients = (dish.ingredients || []).map(function (ing) {
          ing.qtyText = fmt.quantity(ing.qty);
          ing.allergenText = (ing.allergens || []).join("、");
          return ing;
        });
        dish.steps = (dish.steps || []).map(function (step, index) {
          return { n: String(index + 1).padStart(2, "0"), text: step };
        });
        wx.setNavigationBarTitle({ title: dish.name });
        page.setData({
          loading: false,
          dish: dish,
          costText: fmt.money(dish.cost),
          takeoutText: fmt.money(dish.takeout),
          savedText: fmt.money(dish.saved),
          difficultyText: fmt.difficulty(dish.difficulty),
        });
      })
      .catch(function (error) {
        page.setData({ loading: false, error: api.friendlyError(error) });
      });
  },

  choosePeople: function (event) {
    this.setData({ people: Number(event.currentTarget.dataset.value) }, this.loadDish);
  },

  choosePortion: function (event) {
    this.setData({ portion: event.currentTarget.dataset.value }, this.loadDish);
  },

  openMenu: function () {
    wx.switchTab({ url: "/pages/menu/index" });
  },

  onShareAppMessage: function () {
    const dish = this.data.dish;
    return {
      title: dish ? "今晚做 " + dish.name : "智味周计划",
      path: "/pages/detail/index?id=" + encodeURIComponent(this.data.id),
    };
  },
});
