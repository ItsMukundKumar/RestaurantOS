(() => {
  "use strict";

  const app = document.getElementById("customer-app");
  if (!app) return;

  const tableToken = app.dataset.tableToken;
  const quoteUrl = app.dataset.quoteUrl;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const state = {
    menu: null,
    cart: new Map(),
    quote: null,
    quoteSequence: 0,
    quoteTimer: null,
    order: null,
    trackingToken: app.dataset.trackingToken || "",
    trackingTimer: null,
    trackingBusy: false,
    idempotencyKey: "",
    idempotencyPayload: "",
  };
  const $ = (selector) => document.querySelector(selector);
  const menuView = $("#menu-view");
  const trackingView = $("#tracking-view");

  function formatMoney(value) {
    return new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency: "INR",
      maximumFractionDigits: 2,
    }).format(Number(value));
  }

  async function requestJson(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("Accept", "application/json");
    if (options.body) headers.set("Content-Type", "application/json");
    if (options.method && options.method !== "GET") headers.set("X-CSRFToken", csrfToken);
    const response = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers,
    });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("The server returned an unreadable response. Please try again.");
    }
    if (!response.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
    return data;
  }

  function announce(message) {
    $("#live-announcement").textContent = message;
  }

  function setMenuMessage(message, isError = false) {
    const node = $("#menu-message");
    node.textContent = message;
    node.classList.toggle("is-error", isError);
  }

  function makeElement(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function loadMenu() {
    setMenuMessage("Loading today's menu…");
    $("#menu-empty").hidden = true;
    $("#reload-menu").hidden = true;
    try {
      state.menu = await requestJson(`/api/qr/${encodeURIComponent(tableToken)}/`);
      $("#table-name").textContent = state.menu.table?.name || "Your table";
      renderMenu();
      setMenuMessage("");
    } catch (error) {
      setMenuMessage(error.message, true);
      $("#reload-menu").hidden = false;
      $("#menu-empty").hidden = true;
    }
  }

  function renderMenu() {
    const root = $("#menu-categories");
    root.replaceChildren();
    let availableCount = 0;
    for (const category of state.menu?.categories || []) {
      if (!category.items.length) continue;
      availableCount += category.items.length;
      const section = makeElement("section", "category-section");
      section.setAttribute("aria-label", category.name);
      section.append(makeElement("h2", "", category.name));
      const grid = makeElement("div", "menu-grid");
      for (const item of category.items) {
        const card = makeElement("article", "menu-item");
        const copy = makeElement("div", "menu-item-copy");
        copy.append(makeElement("h3", "", item.name));
        if (item.description) copy.append(makeElement("p", "", item.description));
        copy.append(makeElement("div", "menu-item-price", formatMoney(item.price)));
        const add = makeElement("button", "add-button");
        add.type = "button";
        add.dataset.addId = String(item.id);
        add.setAttribute("aria-label", `Add ${item.name} to your order`);
        add.append(makeElement("span", "plus", "+"), document.createTextNode(" Add"));
        card.append(copy, add);
        grid.append(card);
      }
      section.append(grid);
      root.append(section);
    }
    $("#menu-empty").hidden = availableCount > 0;
    $("#cart-checkout").hidden = availableCount === 0;
  }

  function changeQuantity(itemId, delta) {
    const current = state.cart.get(itemId) || 0;
    const next = current + delta;
    if (next <= 0) state.cart.delete(itemId);
    else if (next <= 50) state.cart.set(itemId, next);
    renderCart();
    scheduleQuote();
  }

  function renderCart() {
    const list = $("#cart-items");
    list.replaceChildren();
    const count = [...state.cart.values()].reduce((sum, quantity) => sum + quantity, 0);
    $("#cart-count").textContent = String(count);
    $("#cart-empty").hidden = count > 0;
    $("#cart-checkout").hidden = count === 0 || !state.menu;
    const menuItems = new Map(
      (state.menu?.categories || []).flatMap((category) => category.items).map((item) => [item.id, item]),
    );

    for (const [itemId, quantity] of state.cart) {
      const item = menuItems.get(itemId);
      if (!item) continue;
      const quotedItem = state.quote?.items.find((quoted) => quoted.itemId === itemId);
      const row = makeElement("li", "cart-line");
      const top = makeElement("div", "cart-line-top");
      top.append(
        makeElement("span", "cart-line-name", item.name),
        makeElement("span", "cart-line-sum", quotedItem ? formatMoney(quotedItem.lineTotal) : "—"),
      );
      const controls = makeElement("div", "quantity-control");
      const decrease = makeElement("button", "", "−");
      decrease.type = "button";
      decrease.dataset.changeId = String(itemId);
      decrease.dataset.delta = "-1";
      decrease.setAttribute("aria-label", `Remove one ${item.name}`);
      const output = makeElement("output", "", String(quantity));
      output.setAttribute("aria-label", `${quantity} ordered`);
      const increase = makeElement("button", "", "+");
      increase.type = "button";
      increase.dataset.changeId = String(itemId);
      increase.dataset.delta = "1";
      increase.setAttribute("aria-label", `Add one ${item.name}`);
      const remove = makeElement("button", "remove-item", "Remove");
      remove.type = "button";
      remove.dataset.removeId = String(itemId);
      remove.setAttribute("aria-label", `Remove ${item.name} from your order`);
      controls.append(decrease, output, increase, remove);
      row.append(top, controls);
      list.append(row);
    }
    $("#place-order").disabled = count === 0 || !state.quote;
  }

  function scheduleQuote() {
    window.clearTimeout(state.quoteTimer);
    const sequence = ++state.quoteSequence;
    state.quote = null;
    $("#place-order").disabled = true;
    const quoteMessage = $("#quote-message");
    if (!state.cart.size) {
      quoteMessage.textContent = "";
      $("#subtotal-value").textContent = "—";
      $("#tax-value").textContent = "—";
      $("#total-value").textContent = "—";
      renderCart();
      return;
    }
    $("#subtotal-value").textContent = "—";
    $("#tax-value").textContent = "—";
    $("#total-value").textContent = "—";
    quoteMessage.textContent = "Updating total…";
    state.quoteTimer = window.setTimeout(() => loadQuote(sequence), 180);
  }

  async function loadQuote(sequence) {
    try {
      const quote = await requestJson(quoteUrl, {
        method: "POST",
        body: JSON.stringify({
          tableToken,
          items: [...state.cart].map(([itemId, quantity]) => ({ itemId, quantity })),
        }),
      });
      if (sequence !== state.quoteSequence) return;
      state.quote = quote;
      $("#subtotal-value").textContent = formatMoney(quote.subtotal);
      $("#tax-value").textContent = formatMoney(quote.tax);
      $("#total-value").textContent = formatMoney(quote.total);
      $("#tax-label").textContent = `Tax (${quote.taxRate}%)`;
      $("#quote-message").textContent = "Total calculated by the restaurant.";
      $("#quote-message").classList.remove("is-error");
    } catch (error) {
      if (sequence !== state.quoteSequence) return;
      state.quote = null;
      $("#quote-message").textContent = error.message;
      $("#quote-message").classList.add("is-error");
    }
    renderCart();
  }

  function createIdempotencyKey() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  async function placeOrder() {
    if (!state.quote || !state.cart.size) return;
    const button = $("#place-order");
    button.disabled = true;
    button.querySelector("span").textContent = "Sending order…";
    $("#quote-message").textContent = "";
    const orderPayload = JSON.stringify({
      tableToken,
      customerName: $("#customer-name").value.trim(),
      customerPhone: $("#customer-phone").value.trim(),
      items: [...state.cart].map(([itemId, quantity]) => ({ itemId, quantity })),
    });
    if (!state.idempotencyKey || state.idempotencyPayload !== orderPayload) {
      state.idempotencyKey = createIdempotencyKey();
      state.idempotencyPayload = orderPayload;
    }
    try {
      const order = await requestJson("/api/orders/", {
        method: "POST",
        headers: { "Idempotency-Key": state.idempotencyKey },
        body: orderPayload,
      });
      state.idempotencyKey = "";
      state.idempotencyPayload = "";
      state.order = order;
      state.trackingToken = order.trackingToken;
      history.replaceState(null, "", `/track/${encodeURIComponent(state.trackingToken)}/`);
      showTracking(order);
      announce(`Order ${order.id} placed. Current status: ${order.status}.`);
    } catch (error) {
      $("#quote-message").textContent = error.message;
      $("#quote-message").classList.add("is-error");
      button.disabled = false;
      button.querySelector("span").textContent = "Place order";
    }
  }

  const progressSteps = [
    ["pending", "Received"],
    ["accepted", "Accepted"],
    ["preparing", "Preparing"],
    ["ready", "Ready"],
    ["served", "Served"],
  ];

  function renderProgress(status) {
    const list = $("#order-progress");
    list.replaceChildren();
    if (status === "cancelled") {
      list.append(makeElement("li", "progress-cancelled", "This order was cancelled. Please ask your server for help."));
      return;
    }
    const current = progressSteps.findIndex(([value]) => value === status);
    progressSteps.forEach(([value, label], index) => {
      const item = makeElement("li", "progress-step", label);
      if (index < current) item.classList.add("is-complete");
      if (index === current) item.classList.add("is-current");
      if (index === current) item.setAttribute("aria-current", "step");
      list.append(item);
    });
  }

  function renderTracking(order) {
    state.order = order;
    $("#order-number").textContent = `#${order.id}`;
    $("#table-name").textContent = order.table?.name || "Your table";
    $("#tracking-total").textContent = formatMoney(order.total);
    const paymentStatus = order.paymentStatus || "unpaid";
    const badge = $("#payment-badge");
    badge.textContent = `Payment ${paymentStatus}`;
    badge.classList.toggle("is-paid", paymentStatus === "paid");
    const items = $("#tracking-items");
    items.replaceChildren();
    for (const item of order.items || []) {
      const row = makeElement("div", "tracking-item");
      row.append(
        makeElement("span", "", `${item.quantity} × ${item.name}`),
        makeElement("strong", "", formatMoney(item.lineTotal)),
      );
      items.append(row);
    }
    renderProgress(order.status);
    const canPay = paymentStatus !== "paid" && order.status !== "cancelled";
    $("#pay-now").hidden = !canPay;
    $("#payment-message").textContent =
      paymentStatus === "paid" ? "Payment confirmed by the restaurant." :
      paymentStatus === "pending" ? "Payment is awaiting confirmation. You can retry securely if needed." :
      paymentStatus === "failed" ? "The previous payment did not complete. You can try again." :
      "Pay online in test mode if Razorpay test credentials are configured.";
    $("#back-to-menu").href = `/order/${encodeURIComponent(tableToken)}/`;
  }

  function showTracking(order) {
    menuView.hidden = true;
    trackingView.hidden = false;
    if (order) renderTracking(order);
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (state.trackingTimer) window.clearInterval(state.trackingTimer);
    state.trackingTimer = window.setInterval(loadTracking, 12000);
  }

  async function loadTracking() {
    if (!state.trackingToken || state.trackingBusy) return;
    state.trackingBusy = true;
    try {
      const order = await requestJson(`/api/orders/${encodeURIComponent(state.trackingToken)}/`);
      $("#tracking-message").textContent = "";
      renderTracking(order);
    } catch (error) {
      $("#tracking-message").textContent = error.message;
    } finally {
      state.trackingBusy = false;
    }
  }

  function loadRazorpayCheckout() {
    if (window.Razorpay) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://checkout.razorpay.com/v1/checkout.js";
      script.onload = resolve;
      script.onerror = () => reject(new Error("Secure checkout could not be loaded. Check your connection and try again."));
      document.head.append(script);
    });
  }

  async function startPayment() {
    const button = $("#pay-now");
    button.disabled = true;
    $("#payment-message").textContent = "Preparing secure checkout…";
    try {
      const paymentOrder = await requestJson(
        `/api/orders/${encodeURIComponent(state.trackingToken)}/payment/`,
        { method: "POST" },
      );
      await loadRazorpayCheckout();
      const checkout = new window.Razorpay({
        key: paymentOrder.keyId,
        amount: paymentOrder.amount,
        currency: paymentOrder.currency,
        name: state.menu?.restaurant?.name || "RestaurantOS",
        description: `Order #${state.order?.id || ""}`,
        order_id: paymentOrder.providerOrderId,
        prefill: {
          name: state.order?.customerName || "",
          contact: state.order?.customerPhone || "",
        },
        theme: { color: "#245c43" },
        handler: async (response) => {
          $("#payment-message").textContent = "Verifying payment with Razorpay…";
          try {
            const result = await requestJson("/api/payments/verify/", {
              method: "POST",
              body: JSON.stringify({
                trackingToken: state.trackingToken,
                paymentId: response.razorpay_payment_id,
                signature: response.razorpay_signature,
              }),
            });
            if (result.paymentStatus !== "paid") {
              throw new Error("Payment has not been confirmed yet. Please check the status before trying again.");
            }
            state.order.paymentStatus = result.paymentStatus;
            renderTracking(state.order);
            $("#payment-message").textContent = "Payment confirmed securely.";
            await loadTracking();
          } catch (error) {
            $("#payment-message").textContent = error.message;
            await loadTracking();
          }
        },
        modal: {
          ondismiss: () => {
            if (state.order?.paymentStatus !== "paid") {
              $("#payment-message").textContent = "Checkout closed. No payment success was assumed.";
            }
          },
        },
      });
      $("#payment-message").textContent = "Complete payment in the secure Razorpay window.";
      checkout.open();
    } catch (error) {
      $("#payment-message").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  $("#menu-categories").addEventListener("click", (event) => {
    const button = event.target.closest("[data-add-id]");
    if (!button) return;
    const itemId = Number(button.dataset.addId);
    const current = state.cart.get(itemId) || 0;
    if (current >= 50) {
      announce("The maximum quantity for one dish is 50.");
      return;
    }
    state.cart.set(itemId, current + 1);
    renderCart();
    scheduleQuote();
    announce(`${button.getAttribute("aria-label").replace(/^Add | to your order$/g, "")} added.`);
  });

  $("#cart-items").addEventListener("click", (event) => {
    const remove = event.target.closest("[data-remove-id]");
    if (remove) {
      state.cart.delete(Number(remove.dataset.removeId));
      renderCart();
      scheduleQuote();
      return;
    }
    const change = event.target.closest("[data-change-id]");
    if (change) changeQuantity(Number(change.dataset.changeId), Number(change.dataset.delta));
  });

  $("#reload-menu").addEventListener("click", loadMenu);
  $("#place-order").addEventListener("click", placeOrder);
  $("#pay-now").addEventListener("click", startPayment);

  if (state.trackingToken) {
    showTracking(null);
    $("#tracking-message").textContent = "Loading your order…";
    $("#pay-now").hidden = true;
    loadTracking();
  } else {
    loadMenu();
  }
})();
