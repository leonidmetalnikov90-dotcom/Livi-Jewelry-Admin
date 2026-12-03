(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const state = {
    authenticated: false,
    tab: "add",
    mode: "line",
    photos: [], // { id, file, previewUrl, isHeic }
    products: [],
    counts: { all: 0, in_stock: 0, sold: 0 },
    statusFilter: "all",
    searchQuery: "",
    publishPollTimer: null,
    lastPublishState: "idle",
    activePriceProduct: null,
    activePhotosProduct: null,
    editPhotos: [], // { id, kind: 'existing'|'new', relPath?, file?, previewUrl, fallbackUrl? }
    activeDeleteProduct: null,
    lastParsedLine: null,
    parseTimer: null,
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatPrice(num) {
    return `${Number(num || 0).toLocaleString("ru-RU")} ₸`;
  }

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, {
      credentials: "same-origin",
      ...options,
    });
    if (res.status === 401 && url !== "/api/login" && url !== "/api/me") {
      setAuthenticated(false);
      throw new Error("Сессия истекла. Войдите снова.");
    }
    return res;
  }

  function setAuthenticated(auth) {
    state.authenticated = auth;
    if (auth) {
      $("loginView").classList.add("hidden");
      $("appShell").classList.remove("hidden");
      loadProducts();
    } else {
      stopPublishPolling();
      $("appShell").classList.add("hidden");
      $("loginView").classList.remove("hidden");
      $("passwordInput").value = "";
      $("loginError").classList.add("hidden");
    }
  }

  async function checkSession() {
    try {
      const res = await apiFetch("/api/me");
      const data = await res.json();
      setAuthenticated(Boolean(data.authenticated));
    } catch {
      setAuthenticated(false);
    }
  }

  // ---- Login / Logout ----
  $("togglePasswordBtn").addEventListener("click", () => {
    const inp = $("passwordInput");
    const isPass = inp.type === "password";
    inp.type = isPass ? "text" : "password";
    $("togglePasswordBtn").textContent = isPass ? "Скрыть" : "Показать";
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = $("passwordInput").value;
    const errBox = $("loginError");
    const btn = $("loginSubmitBtn");
    errBox.classList.add("hidden");
    if (!password) {
      errBox.textContent = "Введите пароль";
      errBox.classList.remove("hidden");
      return;
    }

    btn.disabled = true;
    btn.textContent = "Входим...";
    try {
      const res = await apiFetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const data = await res.json();
      if (!res.ok) {
        errBox.textContent = data.detail || "Ошибка входа";
        errBox.classList.remove("hidden");
        return;
      }
      setAuthenticated(true);
    } catch (err) {
      errBox.textContent = err.message || "Ошибка сети";
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Войти в кабинет";
    }
  });

  $("logoutBtn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/logout", { method: "POST" });
    } catch {
      // ignore
    }
    setAuthenticated(false);
  });

  // ---- Navigation Tabs ----
  function switchTab(tab) {
    state.tab = tab;
    $("tabAdd").classList.toggle("hidden", tab !== "add");
    $("tabCatalog").classList.toggle("hidden", tab !== "catalog");
    $("navAddBtn").classList.toggle("active", tab === "add");
    $("navCatalogBtn").classList.toggle("active", tab === "catalog");
    if (tab === "catalog") {
      loadProducts();
    }
  }

  $("navAddBtn").addEventListener("click", () => switchTab("add"));
  $("navCatalogBtn").addEventListener("click", () => switchTab("catalog"));

  // ---- Publish Status Bar & Polling ----
  function updatePublishBar(pub) {
    if (!pub) return;
    const bar = $("publishBar");
    const text = $("publishText");
    bar.className = `publish-bar state-${pub.state || "idle"}`;
    let msg = pub.message || "Готово к работе";
    if (pub.state === "published" && pub.commit_sha) {
      msg = `Опубликовано (${pub.commit_sha})`;
    } else if (pub.state === "error" && pub.error) {
      msg = `Ошибка: ${pub.error}`;
    }
    text.textContent = msg;

    const prevState = state.lastPublishState;
    state.lastPublishState = pub.state;

    if (pub.state === "updating") {
      startPublishPolling();
    } else {
      stopPublishPolling();
      if (prevState === "updating" && pub.state === "published") {
        showToast("Сайт livijewelry.kz обновлён");
        loadProducts();
      }
    }
  }

  function startPublishPolling() {
    if (state.publishPollTimer) return;
    state.publishPollTimer = setInterval(async () => {
      try {
        const res = await apiFetch("/api/publish-status");
        if (res.ok) {
          const pub = await res.json();
          updatePublishBar(pub);
        }
      } catch {
        // ignore transient errors while polling
      }
    }, 1500);
  }

  function stopPublishPolling() {
    if (state.publishPollTimer) {
      clearInterval(state.publishPollTimer);
      state.publishPollTimer = null;
    }
  }

  // ---- Photo Handling (incl. HEIC preview) ----
  function isHeicFile(file) {
    const name = (file.name || "").toLowerCase();
    return (
      name.endsWith(".heic") ||
      name.endsWith(".heif") ||
      file.type === "image/heic" ||
      file.type === "image/heif"
    );
  }

  async function resolvePreviewUrl(file) {
    if (!isHeicFile(file)) {
      return URL.createObjectURL(file);
    }
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await apiFetch("/api/preview-image", {
        method: "POST",
        body: fd,
      });
      if (res.ok) {
        const blob = await res.blob();
        return URL.createObjectURL(blob);
      }
    } catch {
      // fallback below
    }
    return "";
  }

  function renderManagedPhotoGrid({ gridEl, addTileEl, items, onMakePrimary, onRemove }) {
    gridEl.querySelectorAll(".photo-thumb").forEach((el) => el.remove());

    items.forEach((item, idx) => {
      const tile = document.createElement("div");
      tile.className = `photo-thumb${idx === 0 ? " is-primary" : ""}`;

      if (item.previewUrl) {
        const img = document.createElement("img");
        img.src = item.previewUrl;
        img.alt = `Фото ${idx + 1}`;
        img.onerror = () => {
          if (item.fallbackUrl && !item.fallbackUsed) {
            item.fallbackUsed = true;
            img.src = item.fallbackUrl;
            return;
          }
          // If native browser couldn't decode, fetch server WebP preview
          if (item.file && !item.serverFetched) {
            item.serverFetched = true;
            const fd = new FormData();
            fd.append("file", item.file);
            apiFetch("/api/preview-image", { method: "POST", body: fd })
              .then((r) => (r.ok ? r.blob() : null))
              .then((b) => {
                if (b) {
                  item.previewUrl = URL.createObjectURL(b);
                  img.src = item.previewUrl;
                }
              })
              .catch(() => {});
          }
        };
        tile.appendChild(img);
      } else {
        const placeholder = document.createElement("div");
        placeholder.style.cssText = "padding:12px;font-size:11px;color:#6B665F;text-align:center;margin-top:45%";
        placeholder.textContent = item.loadingPreview
          ? "Готовим фото..."
          : (item.file && item.file.name) || "HEIC фото";
        tile.appendChild(placeholder);
      }

      if (idx === 0) {
        const badge = document.createElement("span");
        badge.className = "photo-badge";
        badge.textContent = "Главное";
        tile.appendChild(badge);
      }

      tile.addEventListener("click", (e) => {
        if (e.target.closest(".photo-remove")) return;
        if (idx > 0) onMakePrimary(idx);
      });

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "photo-remove";
      removeBtn.setAttribute("aria-label", "Удалить фото");
      removeBtn.textContent = "×";
      removeBtn.addEventListener("click", () => onRemove(idx));

      tile.appendChild(removeBtn);
      gridEl.insertBefore(tile, addTileEl);
    });
  }

  function renderPhotoGrid() {
    renderManagedPhotoGrid({
      gridEl: $("photoGrid"),
      addTileEl: $("photoAddTile"),
      items: state.photos,
      onMakePrimary: (idx) => {
        const [picked] = state.photos.splice(idx, 1);
        state.photos.unshift(picked);
        renderPhotoGrid();
      },
      onRemove: (idx) => {
        const [removed] = state.photos.splice(idx, 1);
        if (removed && removed.previewUrl) URL.revokeObjectURL(removed.previewUrl);
        renderPhotoGrid();
      },
    });
  }

  $("photoInput").addEventListener("change", (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    files.forEach((file) => {
      const heic = isHeicFile(file);
      const entry = {
        id: `${Date.now()}_${Math.random().toString(16).slice(2)}`,
        file,
        previewUrl: heic ? "" : URL.createObjectURL(file),
        loadingPreview: heic,
      };
      state.photos.push(entry);
      if (heic) {
        resolvePreviewUrl(file).then((url) => {
          entry.loadingPreview = false;
          entry.previewUrl = url;
          if (state.photos.includes(entry)) renderPhotoGrid();
        });
      }
    });
    renderPhotoGrid();
  });

  // ---- Input Mode Switch & Line Parser ----
  function setMode(mode) {
    state.mode = mode;
    $("modeLineBtn").classList.toggle("active", mode === "line");
    $("modeFieldsBtn").classList.toggle("active", mode === "fields");
    $("modeLineBtn").setAttribute("aria-selected", mode === "line" ? "true" : "false");
    $("modeFieldsBtn").setAttribute("aria-selected", mode === "fields" ? "true" : "false");
    $("modeLinePanel").classList.toggle("hidden", mode !== "line");
    $("modeFieldsPanel").classList.toggle("hidden", mode !== "fields");
    $("linePreorderRow").classList.toggle("hidden", mode !== "line");
    updateBundleEditorVisibility();
  }

  $("modeLineBtn").addEventListener("click", () => setMode("line"));
  $("modeFieldsBtn").addEventListener("click", () => setMode("fields"));

  async function refreshLinePreview() {
    const raw = $("quickLineInput").value.trim();
    const previewBox = $("linePreviewBox");
    const errBox = $("lineParseError");
    if (!raw) {
      previewBox.classList.add("hidden");
      errBox.classList.add("hidden");
      state.lastParsedLine = null;
      return;
    }

    try {
      const res = await apiFetch("/api/parse-line", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: raw }),
      });
      const data = await res.json();
      if (!res.ok) {
        previewBox.classList.add("hidden");
        errBox.textContent = data.detail || "Не удалось распознать строку";
        errBox.classList.remove("hidden");
        state.lastParsedLine = null;
        return;
      }
      state.lastParsedLine = data;
      errBox.classList.add("hidden");
      $("previewCategoryBadge").textContent = data.category_ru || data.category;
      const isPreorder = Boolean(data.preorder || $("linePreorderCheckbox").checked);
      $("previewPreorderBadge").classList.toggle("hidden", !isPreorder);
      $("previewTitleText").textContent = data.title;
      $("previewPriceText").textContent = formatPrice(data.price);

      const list = $("previewElementsList");
      if (data.elements && data.elements.length > 1) {
        list.innerHTML = data.elements
          .map((el) => `<li>${escapeHtml(el.name)} — ${formatPrice(el.price)}</li>`)
          .join("");
        list.classList.remove("hidden");
      } else {
        list.innerHTML = "";
        list.classList.add("hidden");
      }
      previewBox.classList.remove("hidden");
    } catch {
      // ignore transient
    }
  }

  $("quickLineInput").addEventListener("input", () => {
    clearTimeout(state.parseTimer);
    state.parseTimer = setTimeout(refreshLinePreview, 220);
  });

  $("linePreorderCheckbox").addEventListener("change", refreshLinePreview);

  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("quickLineInput").value = btn.dataset.example || "";
      refreshLinePreview();
    });
  });

  $("copyToFieldsBtn").addEventListener("click", () => {
    const p = state.lastParsedLine;
    if (!p) return;
    $("titleInput").value = p.title.replace(/\s*\(под заказ\)\s*/i, "").trim();
    $("priceInput").value = p.price;
    $("categorySelect").value = p.category;
    $("preorderCheckbox").checked = Boolean(p.preorder || $("linePreorderCheckbox").checked);
    $("bundleRows").innerHTML = "";
    if (p.elements && p.elements.length > 1) {
      p.elements.forEach((el) => addBundleRow(el.name, el.price));
    }
    setMode("fields");
  });

  function updateBundleEditorVisibility() {
    const isSets = $("categorySelect").value === "Sets";
    $("bundleEditorBlock").classList.toggle("hidden", !isSets);
  }

  $("categorySelect").addEventListener("change", updateBundleEditorVisibility);

  function addBundleRow(name = "", price = "") {
    const row = document.createElement("div");
    row.className = "bundle-row";
    row.innerHTML = `
      <input type="text" class="text-input bundle-name" placeholder="Например: Колье" value="${escapeHtml(name)}">
      <input type="number" inputmode="numeric" class="text-input bundle-price" placeholder="Цена" value="${escapeHtml(price)}">
      <button type="button" class="btn-ghost" aria-label="Убрать элемент">×</button>
    `;
    row.querySelector("button").addEventListener("click", () => row.remove());
    $("bundleRows").appendChild(row);
  }

  $("addBundleItemBtn").addEventListener("click", () => addBundleRow());

  // ---- Submit New Product & Duplicate Check ----
  function buildProductFormData(force = false) {
    const fd = new FormData();
    state.photos.forEach((p) => fd.append("files", p.file));
    fd.append("mode", state.mode);
    fd.append("force", force ? "true" : "false");

    if (state.mode === "line") {
      fd.append("quick_line", $("quickLineInput").value.trim());
      fd.append("preorder", $("linePreorderCheckbox").checked ? "true" : "false");
    } else {
      fd.append("title", $("titleInput").value.trim());
      fd.append("price", $("priceInput").value.trim() || "0");
      fd.append("category", $("categorySelect").value);
      fd.append("preorder", $("preorderCheckbox").checked ? "true" : "false");
      fd.append("materials", $("materialsInput").value.trim());
      fd.append("description", $("descriptionInput").value.trim());

      if ($("categorySelect").value === "Sets") {
        const items = [];
        $("bundleRows").querySelectorAll(".bundle-row").forEach((row) => {
          const n = row.querySelector(".bundle-name").value.trim();
          const pr = Number(row.querySelector(".bundle-price").value || 0);
          if (n && pr > 0) items.push({ name: n, price: pr });
        });
        if (items.length > 0) {
          fd.append("bundle_items_json", JSON.stringify(items));
        }
      }
    }
    return fd;
  }

  async function submitNewProduct(force = false) {
    const errBox = $("addFormError");
    const btn = $("publishProductBtn");
    errBox.classList.add("hidden");

    if (!state.photos.length) {
      errBox.textContent = "Добавьте хотя бы одну фотографию украшения.";
      errBox.classList.remove("hidden");
      return;
    }

    btn.disabled = true;
    btn.textContent = "Проверяем и отправляем...";
    try {
      const res = await apiFetch("/api/products", {
        method: "POST",
        body: buildProductFormData(force),
      });
      const data = await res.json();

      if (res.status === 409 && data.existing_product) {
        openDuplicateModal(data);
        return;
      }

      if (!res.ok) {
        errBox.textContent = data.detail || "Не удалось добавить товар";
        errBox.classList.remove("hidden");
        return;
      }

      // Reset form cleanly
      state.photos.forEach((p) => p.previewUrl && URL.revokeObjectURL(p.previewUrl));
      state.photos = [];
      renderPhotoGrid();
      $("quickLineInput").value = "";
      $("linePreviewBox").classList.add("hidden");
      $("lineParseError").classList.add("hidden");
      $("linePreorderCheckbox").checked = false;
      $("titleInput").value = "";
      $("priceInput").value = "";
      $("preorderCheckbox").checked = false;
      $("materialsInput").value = "";
      $("descriptionInput").value = "";
      $("bundleRows").innerHTML = "";

      updatePublishBar(data.publish);
      showToast("Товар добавлен, обновляем сайт...");
      switchTab("catalog");
    } catch (err) {
      errBox.textContent = err.message || "Ошибка отправки";
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Опубликовать на сайте";
    }
  }

  $("addProductForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitNewProduct(false);
  });

  function openDuplicateModal(dupData) {
    const p = dupData.existing_product;
    $("dupReasonText").textContent = dupData.detail || "Обнаружен похожий товар в каталоге.";
    const statusLabel = p.inStock ? "В наличии" : "Продано";
    const imgSrc = p.image ? `/site-assets/${encodeURIComponent(p.image.replace(/^assets\//, ""))}` : "";
    $("dupExistingCard").innerHTML = `
      ${imgSrc ? `<img src="${imgSrc}" alt="">` : ""}
      <div>
        <div class="product-meta-row">
          <span class="sku-tag">${escapeHtml(p.sku || p.id)}</span>
          <span class="status-pill ${p.inStock ? "in-stock" : "sold"}">${statusLabel}</span>
        </div>
        <div class="product-title">${escapeHtml(p.title)}</div>
        <div class="product-price">${formatPrice(p.price)}</div>
      </div>
    `;
    $("duplicateModal").classList.remove("hidden");
  }

  $("dupCancelBtn").addEventListener("click", () => {
    $("duplicateModal").classList.add("hidden");
  });

  $("dupForceBtn").addEventListener("click", () => {
    $("duplicateModal").classList.add("hidden");
    submitNewProduct(true);
  });

  // ---- Catalog Management ----
  async function loadProducts(syncRemote = false) {
    try {
      const params = new URLSearchParams();
      if (state.statusFilter !== "all") params.set("status", state.statusFilter);
      if (state.searchQuery) params.set("q", state.searchQuery);
      if (syncRemote) params.set("sync", "true");
      const res = await apiFetch(`/api/products?${params.toString()}`);
      if (!res.ok) return;
      const data = await res.json();
      state.products.forEach((p) => {
        if (p._optimisticThumbUrl && p._optimisticThumbUrl.startsWith("blob:")) {
          URL.revokeObjectURL(p._optimisticThumbUrl);
        }
      });
      state.products = data.products || [];
      state.counts = data.counts || { all: 0, in_stock: 0, sold: 0 };
      renderCatalog();
      if (data.publish) updatePublishBar(data.publish);
    } catch {
      // handled by apiFetch
    }
  }

  function renderCatalog() {
    $("countAll").textContent = state.counts.all ?? 0;
    $("countInStock").textContent = state.counts.in_stock ?? 0;
    $("countSold").textContent = state.counts.sold ?? 0;

    const list = $("catalogList");
    const empty = $("catalogEmpty");

    if (!state.products.length) {
      list.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }

    empty.classList.add("hidden");
    list.innerHTML = state.products
      .map((p) => {
        const rel = (p.image || "").replace(/^assets\//, "");
        const thumbRel = rel.replace(/\.webp$/i, "-400w.webp");
        const imgUrl = p._optimisticThumbUrl || (rel ? `/site-assets/${encodeURIComponent(thumbRel)}` : "");
        const fallbackUrl = p._optimisticThumbUrl ? "" : rel ? `/site-assets/${encodeURIComponent(rel)}` : "";
        const stockBadge = p.inStock
          ? `<span class="status-pill in-stock">В наличии</span>`
          : `<span class="status-pill sold">Продано</span>`;
        const preorderBadge = p.preorder
          ? `<span class="status-pill preorder">Под заказ</span>`
          : "";
        const stockBtn = p.inStock
          ? `<button type="button" class="action-btn btn-sold" data-action="sold" data-id="${escapeHtml(p.id)}">Продано</button>`
          : `<button type="button" class="action-btn btn-restock" data-action="restock" data-id="${escapeHtml(p.id)}">Вернуть в наличие</button>`;
        const basePhotoCount = Array.isArray(p.images) && p.images.length ? p.images.length : p.image ? 1 : 0;
        const photoCount = p._optimisticPhotoCount ?? basePhotoCount;

        return `
          <article class="product-card ${p.inStock ? "" : "is-sold"}">
            <div class="product-top">
              ${
                imgUrl
                  ? `<img class="product-thumb product-thumb--clickable" data-action="photos" data-id="${escapeHtml(p.id)}" src="${imgUrl}" onerror="if(this.dataset.fb){this.onerror=null;this.src=this.dataset.fb;}" data-fb="${fallbackUrl}" alt="${escapeHtml(p.title)}" title="Добавить или изменить фото" loading="lazy">`
                  : `<div class="product-thumb product-thumb--clickable" data-action="photos" data-id="${escapeHtml(p.id)}" title="Добавить фото"></div>`
              }
              <div class="product-info">
                <div>
                  <div class="product-meta-row">
                    <span class="sku-tag">${escapeHtml(p.sku || p.id)} · ${escapeHtml(p.category_ru)}</span>
                    ${stockBadge}
                    ${preorderBadge}
                  </div>
                  <div class="product-title">${escapeHtml(p.title)}</div>
                </div>
                <div class="product-price">${formatPrice(p.price)}</div>
              </div>
            </div>
            <div class="product-actions">
              ${stockBtn}
              <button type="button" class="action-btn btn-photos" data-action="photos" data-id="${escapeHtml(p.id)}">+ Фото (${photoCount})</button>
              <button type="button" class="action-btn" data-action="price" data-id="${escapeHtml(p.id)}">Изменить цену</button>
              <button type="button" class="action-btn btn-del" data-action="delete" data-id="${escapeHtml(p.id)}" aria-label="Удалить">Удалить</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  $("catalogList").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const id = btn.dataset.id;
    const product = state.products.find((p) => p.id === id);
    if (!product) return;

    if (action === "sold" || action === "restock") {
      const inStock = action === "restock";
      btn.disabled = true;
      try {
        const res = await apiFetch(`/api/products/${encodeURIComponent(id)}/stock`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ in_stock: inStock }),
        });
        const data = await res.json();
        if (!res.ok) {
          showToast(data.detail || "Ошибка обновления");
          return;
        }
        // Optimistic UI update
        product.inStock = inStock;
        if (inStock) {
          state.counts.in_stock += 1;
          state.counts.sold = Math.max(0, state.counts.sold - 1);
        } else {
          state.counts.in_stock = Math.max(0, state.counts.in_stock - 1);
          state.counts.sold += 1;
        }
        renderCatalog();
        updatePublishBar(data.publish);
        showToast(inStock ? "Возвращено в наличие" : "Отмечено как проданное");
      } catch (err) {
        showToast(err.message || "Ошибка сети");
      } finally {
        btn.disabled = false;
      }
      return;
    }

    if (action === "photos") {
      openPhotosModal(product);
      return;
    }

    if (action === "price") {
      state.activePriceProduct = product;
      $("priceModalProduct").textContent = product.title;
      $("modalPriceInput").value = product.price;
      $("priceModal").classList.remove("hidden");
      setTimeout(() => $("modalPriceInput").focus(), 50);
      return;
    }

    if (action === "delete") {
      state.activeDeleteProduct = product;
      $("deleteModalProduct").textContent = `«${product.title}» (${formatPrice(product.price)}) будет удалён с сайта и из фидов.`;
      $("deleteModal").classList.remove("hidden");
    }
  });

  // Price Modal
  $("priceCancelBtn").addEventListener("click", () => {
    $("priceModal").classList.add("hidden");
    state.activePriceProduct = null;
  });

  $("priceModalForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const product = state.activePriceProduct;
    if (!product) return;
    const newPrice = Number($("modalPriceInput").value || 0);
    if (newPrice <= 0) {
      showToast("Укажите корректную цену");
      return;
    }
    $("priceModal").classList.add("hidden");
    try {
      const res = await apiFetch(`/api/products/${encodeURIComponent(product.id)}/price`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ price: newPrice }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Ошибка изменения цены");
        return;
      }
      product.price = newPrice;
      renderCatalog();
      updatePublishBar(data.publish);
      showToast("Цена обновлена, публикуем...");
    } catch (err) {
      showToast(err.message || "Ошибка сети");
    }
  });

  // Photos Modal
  function renderEditPhotoGrid() {
    renderManagedPhotoGrid({
      gridEl: $("editPhotoGrid"),
      addTileEl: $("editPhotoAddTile"),
      items: state.editPhotos,
      onMakePrimary: (idx) => {
        const [picked] = state.editPhotos.splice(idx, 1);
        state.editPhotos.unshift(picked);
        renderEditPhotoGrid();
      },
      onRemove: (idx) => {
        if (state.editPhotos.length <= 1) {
          showToast("У товара должно остаться хотя бы одно фото");
          return;
        }
        const [removed] = state.editPhotos.splice(idx, 1);
        if (removed && removed.kind === "new" && removed.previewUrl) {
          URL.revokeObjectURL(removed.previewUrl);
        }
        renderEditPhotoGrid();
      },
    });
  }

  function closePhotosModal() {
    $("photosModal").classList.add("hidden");
    state.editPhotos.forEach((item) => {
      if (item.kind === "new" && item.previewUrl && !item._keepPreviewUrl) {
        URL.revokeObjectURL(item.previewUrl);
      }
    });
    state.editPhotos = [];
    state.activePhotosProduct = null;
    $("photosError").classList.add("hidden");
  }

  async function openPhotosModal(product) {
    if (product._photosPending) {
      try {
        const stRes = await apiFetch("/api/publish-status");
        if (stRes.ok) {
          const pub = await stRes.json();
          updatePublishBar(pub);
          if (pub.state === "updating") {
            showToast("Фото этого товара сейчас публикуются (~15 сек), дождитесь завершения");
            return;
          }
          await loadProducts();
          const refreshed = state.products.find((p) => p.id === product.id);
          if (!refreshed) return;
          product = refreshed;
        }
      } catch {
        showToast("Фото этого товара ещё обновляются, подождите...");
        return;
      }
    }

    state.activePhotosProduct = product;
    $("photosModalProduct").textContent = product.title;
    $("photosError").classList.add("hidden");

    const existingList =
      Array.isArray(product.images) && product.images.length
        ? product.images
        : product.image
        ? [product.image]
        : [];

    state.editPhotos = existingList.map((rawPath, idx) => {
      const cleanRel = String(rawPath).replace(/^\/+/, "");
      const assetRel = cleanRel.replace(/^assets\//, "");
      const thumbRel = assetRel.replace(/\.webp$/i, "-400w.webp");
      return {
        id: `ex_${idx}_${assetRel}`,
        kind: "existing",
        relPath: cleanRel,
        previewUrl: `/site-assets/${encodeURIComponent(thumbRel)}`,
        fallbackUrl: `/site-assets/${encodeURIComponent(assetRel)}`,
      };
    });

    renderEditPhotoGrid();
    $("photosModal").classList.remove("hidden");
  }

  $("editPhotoInput").addEventListener("change", (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    files.forEach((file) => {
      const heic = isHeicFile(file);
      const entry = {
        id: `new_${Date.now()}_${Math.random().toString(16).slice(2)}`,
        kind: "new",
        file,
        previewUrl: heic ? "" : URL.createObjectURL(file),
        loadingPreview: heic,
      };
      state.editPhotos.push(entry);
      if (heic) {
        resolvePreviewUrl(file).then((url) => {
          entry.loadingPreview = false;
          entry.previewUrl = url;
          if (state.editPhotos.includes(entry)) renderEditPhotoGrid();
        });
      }
    });
    renderEditPhotoGrid();
  });

  $("photosCancelBtn").addEventListener("click", closePhotosModal);

  $("photosSaveBtn").addEventListener("click", async () => {
    const product = state.activePhotosProduct;
    if (!product) return;
    const errBox = $("photosError");
    errBox.classList.add("hidden");

    if (!state.editPhotos.length) {
      errBox.textContent = "Добавьте хотя бы одну фотографию.";
      errBox.classList.remove("hidden");
      return;
    }

    const btn = $("photosSaveBtn");
    btn.disabled = true;
    btn.textContent = "Сохраняем...";

    try {
      const fd = new FormData();
      const layout = [];
      let newIdx = 0;
      state.editPhotos.forEach((item) => {
        if (item.kind === "existing" && item.relPath) {
          layout.push(`existing:${item.relPath}`);
        } else if (item.kind === "new" && item.file) {
          layout.push(`new:${newIdx}`);
          fd.append("files", item.file);
          newIdx += 1;
        }
      });
      fd.append("layout_json", JSON.stringify(layout));

      const res = await apiFetch(`/api/products/${encodeURIComponent(product.id)}/images`, {
        method: "PATCH",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        errBox.textContent = data.detail || "Ошибка сохранения фотографий";
        errBox.classList.remove("hidden");
        return;
      }

      product._photosPending = true;
      product._optimisticPhotoCount = state.editPhotos.length;
      const firstItem = state.editPhotos[0];
      if (firstItem && firstItem.kind === "existing" && firstItem.relPath) {
        product.image = firstItem.relPath;
        product._optimisticThumbUrl = "";
      } else if (firstItem && firstItem.kind === "new" && firstItem.previewUrl) {
        firstItem._keepPreviewUrl = true;
        product._optimisticThumbUrl = firstItem.previewUrl;
      }

      closePhotosModal();
      renderCatalog();
      updatePublishBar(data.publish);
      showToast("Фотографии сохранены, обновляем сайт...");
    } catch (err) {
      errBox.textContent = err.message || "Ошибка сети";
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Сохранить фото";
    }
  });

  // Delete Modal
  $("deleteCancelBtn").addEventListener("click", () => {
    $("deleteModal").classList.add("hidden");
    state.activeDeleteProduct = null;
  });

  $("deleteConfirmBtn").addEventListener("click", async () => {
    const product = state.activeDeleteProduct;
    if (!product) return;
    $("deleteModal").classList.add("hidden");
    try {
      const res = await apiFetch(`/api/products/${encodeURIComponent(product.id)}`, {
        method: "DELETE",
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Ошибка удаления");
        return;
      }
      state.products = state.products.filter((p) => p.id !== product.id);
      state.counts.all = Math.max(0, state.counts.all - 1);
      if (product.inStock) {
        state.counts.in_stock = Math.max(0, state.counts.in_stock - 1);
      } else {
        state.counts.sold = Math.max(0, state.counts.sold - 1);
      }
      renderCatalog();
      updatePublishBar(data.publish);
      showToast("Товар удалён, обновляем сайт...");
    } catch (err) {
      showToast(err.message || "Ошибка сети");
    }
  });

  // Search & Filter
  let searchTimer = null;
  $("searchInput").addEventListener("input", () => {
    const val = $("searchInput").value;
    $("clearSearchBtn").classList.toggle("hidden", !val);
    state.searchQuery = val.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadProducts(), 180);
  });

  $("clearSearchBtn").addEventListener("click", () => {
    $("searchInput").value = "";
    $("clearSearchBtn").classList.add("hidden");
    state.searchQuery = "";
    loadProducts();
  });

  document.querySelectorAll(".filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll(".filter-pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.statusFilter = pill.dataset.status || "all";
      loadProducts();
    });
  });

  $("syncBtn").addEventListener("click", async () => {
    const btn = $("syncBtn");
    btn.disabled = true;
    btn.textContent = "↻ ...";
    try {
      await loadProducts(true);
      showToast("Каталог синхронизирован с GitHub");
    } finally {
      btn.disabled = false;
      btn.textContent = "↻ Обновить";
    }
  });

  checkSession();
})();
