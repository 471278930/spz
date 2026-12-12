"""The window: goods catalogue, run panel and log, over ``Controller``.  All text is Chinese."""
from __future__ import annotations

import queue
from tkinter import filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk

from ..goods import DEFAULT_SHOUT_PREFIX, Good, GoodsError, parse_wan_to_silver, silver_to_wan_str
from ..server import SERVER_LABELS
from ..winapi import current_process_elevated
from .controller import Controller, ControllerError

BG, PANEL, PANEL2, LINE = "#0e1217", "#151b23", "#1c2430", "#263140"
TEXT, MUTED, DISABLED_TEXT = "#e6edf3", "#8b98a8", "#647080"
ACCENT, OK, BAD, WARN = "#4f8cff", "#2ecc8f", "#e5534b", "#e8b04a"
FONT = "Microsoft YaHei UI"
MODES = {"观察（只识别）": "observe", "填价（填金额并勾确认）": "fill", "全自动（自动点交易）": "auto"}
TRADE_KINDS = {"只交易物品": "items", "只交易召唤兽": "summons", "物品和召唤兽": "both"}
MATCH_LABELS = {"OCR 文字识别": "ocr", "像素模板（逐字）": "glyph"}
_MAX_LOG_BOX_LINES = 1000
_MAX_RESULT_BOX_LINES = 500


def font(size: int = 13, weight: str = "normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


class App(ctk.CTk):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.c = controller
        self.title("收货助手")
        self.geometry("1260x780")
        self.minsize(1080, 660)
        self.configure(fg_color=BG)
        ctk.set_appearance_mode("dark")
        self.log_listener = None
        self._group_open: dict[str, bool] = {}
        self._group_names: dict[str, str] = {}
        self._item_keys: dict[str, tuple[str, str, str]] = {}
        # Multi-window control: the left list of game windows and which one the right panel edits.
        self._selected_hwnd: int | None = None
        self._win_cards: dict[int, ctk.CTkButton] = {}
        self._log_filter_hwnd: int | None = None
        self._log_label_to_hwnd: dict[str, int] = {}
        self._updating_shout_box: bool = False
        self._build_sidebar()
        self.pages: dict[str, ctk.CTkFrame] = {}
        host = ctk.CTkFrame(self, fg_color="transparent")
        host.grid(row=0, column=1, sticky="nsew", padx=(0, 18), pady=18)
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        for name, builder in (("货物", self._goods_page), ("运行", self._run_page), ("日志", self._log_page)):
            page = ctk.CTkFrame(host, fg_color=PANEL, corner_radius=16)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = page
            builder(page)
        self.show("货物")
        self.refresh_goods()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(120, self._poll)

    # ---- chrome -----------------------------------------------------------------------------------------------
    def _build_sidebar(self) -> None:
        side = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0, width=240)
        side.grid(row=0, column=0, sticky="ns", padx=(0, 18))
        side.grid_propagate(False)
        ctk.CTkLabel(side, text="收货助手", font=font(24, "bold"), text_color=TEXT).pack(anchor="w", padx=20, pady=(26, 2))
        ctk.CTkLabel(side, text="梦幻西游 · 面对面交易", font=font(12), text_color=MUTED).pack(anchor="w", padx=20, pady=(0, 4))
        self.server_note = ctk.CTkLabel(side, text="", font=font(11), text_color=ACCENT)
        self.server_note.pack(anchor="w", padx=20, pady=(0, 18))
        self._update_server_note()
        self.nav: dict[str, ctk.CTkButton] = {}
        for name in ("货物", "运行", "日志"):
            b = ctk.CTkButton(side, text=f"   {name}", anchor="w", height=40, corner_radius=10, font=font(14),
                              fg_color="transparent", hover_color=PANEL2, text_color=TEXT,
                              command=lambda n=name: self.show(n))
            b.pack(fill="x", padx=14, pady=3)
            self.nav[name] = b

        self.state_dot = ctk.CTkLabel(side, text="● 空闲", font=font(13), text_color=MUTED)
        self.state_dot.pack(side="bottom", anchor="w", padx=20, pady=(4, 18))
        if current_process_elevated() is False:
            ctk.CTkLabel(side, text="⚠ 未以管理员运行\n游戏的点击会被系统拦截", font=font(11), text_color=WARN,
                         justify="left").pack(side="bottom", anchor="w", padx=20, pady=(4, 4))

        shout_card = ctk.CTkFrame(side, fg_color=PANEL2, corner_radius=12)
        shout_card.pack(side="bottom", fill="x", padx=12, pady=(8, 8))
        shout_head = ctk.CTkFrame(shout_card, fg_color="transparent")
        shout_head.pack(fill="x", padx=10, pady=(10, 4))
        self.shout_title = ctk.CTkLabel(shout_head, text="喊话文本", font=font(12, "bold"), text_color=TEXT)
        self.shout_title.pack(side="left")
        self.copy_shout_btn = ctk.CTkButton(shout_head, text="复制", width=44, height=24, font=font(11),
                                            fg_color=LINE, hover_color=ACCENT, command=self._copy_shout_text)
        self.copy_shout_btn.pack(side="right")
        self.regen_shout_btn = ctk.CTkButton(shout_head, text="重生成", width=50, height=24, font=font(11),
                                             fg_color=LINE, hover_color=ACCENT, command=self._regenerate_shout_text)
        self.regen_shout_btn.pack(side="right", padx=(0, 4))
        self.shout_target_label = ctk.CTkLabel(shout_card, text="", font=font(11), text_color=ACCENT, anchor="w")
        self.shout_target_label.pack(fill="x", padx=10, pady=(0, 4))
        self.shout_prefix = ctk.CTkEntry(shout_card, height=28, font=font(12), fg_color=BG, border_color=LINE,
                                         placeholder_text="前缀，如 #Y天台收")
        self.shout_prefix.insert(0, self.c.shout_prefix_for())
        self.shout_prefix.pack(fill="x", padx=10, pady=(0, 6))
        self.shout_prefix.bind("<KeyRelease>", lambda _e: self._on_shout_prefix_changed())
        self.shout_prefix.bind("<FocusOut>", lambda _e: self._save_shout_prefix())
        self.shout_prefix.bind("<Return>", lambda _e: self._save_shout_prefix())
        self.shout_box = ctk.CTkTextbox(shout_card, height=150, font=font(12), fg_color=BG, text_color=TEXT,
                                        border_width=1, border_color=LINE, wrap="word")
        self.shout_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.shout_box.bind("<KeyRelease>", lambda _e: self._on_shout_box_edited())
        self.shout_box.bind("<FocusOut>", lambda _e: self._on_shout_box_edited())
        self.shout_box.bind("<<Paste>>", lambda _e: self.after(10, self._on_shout_box_edited))

    def show(self, name: str) -> None:
        for n, page in self.pages.items():
            page.lift() if n == name else None
        for n, b in self.nav.items():
            b.configure(fg_color=PANEL2 if n == name else "transparent")

    def title_row(self, parent, text: str, sub: str = "") -> ctk.CTkFrame:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=26, pady=(22, 8))
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.pack(side="left")
        ctk.CTkLabel(box, text=text, font=font(20, "bold"), text_color=TEXT).pack(anchor="w")
        if sub:
            ctk.CTkLabel(box, text=sub, font=font(12), text_color=MUTED).pack(anchor="w")
        return row

    # ---- shout text -------------------------------------------------------------------------------------------
    def _shout_scope(self) -> tuple[int | None, str, str]:
        """Return ``(hwnd, server, target_label)`` for the sidebar shout editor."""
        hwnd = self._selected_hwnd
        info = self.c.window_info(hwnd) if hwnd is not None else None
        if info is not None:
            who = info.role or info.label
            return hwnd, info.server, f"账号：{who}"
        return None, self.c.current_server, f"区服默认：{self.c.current_server}"

    def _save_shout_prefix(self) -> None:
        _, srv, _ = self._shout_scope()
        prefix = self.shout_prefix.get()
        if prefix != self.c.shout_prefix_for(srv):
            self.c.save_shout_prefix(prefix, server=srv)

    def _load_shout_prefix(self) -> None:
        _, srv, _ = self._shout_scope()
        prefix = self.c.shout_prefix_for(srv)
        if self.shout_prefix.get() != prefix:
            self.shout_prefix.delete(0, "end")
            self.shout_prefix.insert(0, prefix)

    def _on_shout_prefix_changed(self) -> None:
        hwnd, srv, _ = self._shout_scope()
        self.c.clear_custom_shout_text(srv, hwnd=hwnd)
        if hwnd is not None:
            self.c.clear_custom_shout_text(srv)
        self.refresh_shout_text()

    def _on_shout_box_edited(self) -> None:
        if self._updating_shout_box:
            return
        hwnd, srv, _ = self._shout_scope()
        text = self.shout_box.get("1.0", "end-1c")
        baseline = (
            self.c.effective_shout_text(srv, hwnd=hwnd)
            if (self.c.has_custom_shout_text(srv, hwnd=hwnd)
                or (hwnd is not None and self.c.has_custom_shout_text(srv)))
            else self.c.shout_text(self.shout_prefix.get(), server=srv)
        )
        if not self.c.has_custom_shout_text(srv, hwnd=hwnd) and text == baseline:
            return
        self.c.save_custom_shout_text(text, srv, hwnd=hwnd)
        self.shout_title.configure(text="喊话文本（已手改）")

    def _regenerate_shout_text(self) -> None:
        hwnd, srv, _ = self._shout_scope()
        self.c.clear_custom_shout_text(srv, hwnd=hwnd)
        if hwnd is not None:
            self.c.clear_custom_shout_text(srv)
        self.refresh_shout_text()

    def refresh_shout_text(self) -> None:
        hwnd, srv, label = self._shout_scope()
        custom = self.c.has_custom_shout_text(srv, hwnd=hwnd)
        if custom:
            text = self.c.effective_shout_text(srv, hwnd=hwnd)
        elif hwnd is not None and self.c.has_custom_shout_text(srv):
            text = self.c.effective_shout_text(srv, hwnd=hwnd)
        else:
            text = self.c.shout_text(self.shout_prefix.get(), server=srv)
        self.shout_title.configure(text="喊话文本（已手改）" if custom else "喊话文本")
        self.shout_target_label.configure(text=label)
        if self.shout_box.get("1.0", "end-1c") == text:
            return
        self._updating_shout_box = True
        try:
            self.shout_box.delete("1.0", "end")
            if text:
                self.shout_box.insert("1.0", text)
        finally:
            self._updating_shout_box = False

    def _copy_shout_text(self) -> None:
        text = self.shout_box.get("1.0", "end-1c").strip()
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.copy_shout_btn.configure(text="已复制")
        self.after(1500, lambda: self.copy_shout_btn.winfo_exists() and self.copy_shout_btn.configure(text="复制"))

    # ---- goods page -------------------------------------------------------------------------------------------
    def _goods_page(self, page) -> None:
        row = self.title_row(page, "货物清单", "勾选分类或货物决定收购范围；累计收够就不再收")
        ctk.CTkButton(row, text="＋ 新增货物", height=38, width=116, font=font(13, "bold"), fg_color=ACCENT,
                      command=lambda: GoodDialog(self, None)).pack(side="right")
        self.export_btn = ctk.CTkButton(row, text="导出 Excel", height=38, width=96, font=font(13), fg_color=PANEL2,
                                        hover_color=LINE, command=self._export_excel)
        self.export_btn.pack(side="right", padx=(0, 8))
        self.import_btn = ctk.CTkButton(row, text="导入 Excel", height=38, width=96, font=font(13), fg_color=PANEL2,
                                        hover_color=LINE, command=self._import_excel)
        self.import_btn.pack(side="right", padx=(0, 8))
        self.digits_btn = ctk.CTkButton(row, text="采集数字字模", height=38, width=116, font=font(13), fg_color=PANEL2,
                                        hover_color=LINE, command=lambda: DigitsDialog(self))
        self.digits_btn.pack(side="right", padx=(0, 8))

        server_bar = ctk.CTkFrame(page, fg_color="transparent")
        server_bar.pack(fill="x", padx=26, pady=(0, 6))
        ctk.CTkLabel(server_bar, text="区服清单", font=font(12, "bold"), text_color=TEXT).pack(side="left")
        self.server_picker = ctk.CTkOptionMenu(server_bar, values=self.c.list_servers(), width=230, height=32,
                                               font=font(12), fg_color=PANEL2, button_color=LINE,
                                               button_hover_color=ACCENT, command=self._on_server_change)
        self.server_picker.set(self.c.current_server)
        self.server_picker.pack(side="left", padx=(8, 8))
        ctk.CTkButton(server_bar, text="＋ 新建区服", width=96, height=32, font=font(12), fg_color=PANEL2,
                      hover_color=LINE, command=self._new_server).pack(side="left", padx=(0, 8))
        ctk.CTkButton(server_bar, text="复制清单", width=88, height=32, font=font(12), fg_color=PANEL2,
                      hover_color=LINE, command=self._copy_server_goods).pack(side="left")
        self.server_hint = ctk.CTkLabel(server_bar, text="同一区服的多个窗口共用这份清单与累计数量",
                                        font=font(11), text_color=MUTED)
        self.server_hint.pack(side="right")

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Goods.Treeview", background=PANEL2, fieldbackground=PANEL2, foreground=TEXT, rowheight=36,
                        borderwidth=0, bordercolor=PANEL2, lightcolor=PANEL2, darkcolor=PANEL2, font=(FONT, 11))
        style.configure("Goods.Treeview.Heading", background=LINE, foreground=MUTED, relief="flat", font=(FONT, 10, "bold"))
        style.map("Goods.Treeview", background=[("selected", "#2a3b57")], foreground=[("selected", TEXT)])

        wrap = ctk.CTkFrame(page, fg_color=PANEL2, corner_radius=12)
        wrap.pack(fill="both", expand=True, padx=26, pady=(8, 8))
        cols = (
            ("收购", 50),
            ("别名", 90),
            ("按分类输出", 78),
            ("类别", 56),
            ("识别", 105),
            ("变体", 105),
            ("单价(万)", 84),
            ("已收 / 目标", 90),
            ("模板", 130),
        )
        self.tree = ttk.Treeview(wrap, columns=[c for c, _ in cols], show="tree headings", style="Goods.Treeview")
        self.tree.heading("#0", text="分类 / 名称", anchor="w")
        self.tree.column("#0", width=175, anchor="w", stretch=False)
        for name, width in cols:
            self.tree.heading(name, text=name)
            self.tree.column(name, width=width, anchor="center" if name in ("收购", "按分类输出") else "w",
                             stretch=name == "模板")
        self.tree.tag_configure("group", font=(FONT, 11, "bold"), background="#18202c", foreground=TEXT)
        self.tree.tag_configure("disabled", foreground=DISABLED_TEXT)
        self.tree.tag_configure("full", foreground=MUTED)
        self.tree.tag_configure("missing", foreground=WARN)

        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        bar.pack(side="right", fill="y", pady=8)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<space>", self._toggle_selected_check)

        foot = ctk.CTkFrame(page, fg_color="transparent")
        foot.pack(fill="x", padx=26, pady=(0, 20))
        for text, cmd, width in (
            ("编辑", self._edit, 84),
            ("删除", self._delete, 84),
            ("已收数量清零", self._reset, 116),
            ("全选", lambda: self._check_all(True), 72),
            ("全不选", lambda: self._check_all(False), 78),
        ):
            ctk.CTkButton(foot, text=text, width=width, height=34, font=font(13), fg_color=PANEL2, hover_color=LINE,
                          command=cmd).pack(side="left", padx=(0, 8))
        self.goods_hint = ctk.CTkLabel(foot, text="", font=font(12), text_color=MUTED)
        self.goods_hint.pack(side="right")

    def template_status(self, g: Good) -> tuple[str, bool]:
        store = self.c.store
        if g.category == "召唤兽":
            ok = store.has_summon(g.name)
            return ("✓ 名称已采集" if ok else "✗ 还没采集名称"), ok
        if not store.has_icon(g.name):
            return "✗ 还没采集图标", False
        if g.mode == "悬停" and g.match == "glyph":
            known = set(store.glyphs("text"))
            missing = [ch for ch in dict.fromkeys(g.variant.replace("·", "")) if ch not in known]
            if missing:
                return "✗ 缺字模：" + "".join(missing), False
        return "✓ 已就绪", True

    def refresh_goods(self) -> None:
        for iid, group_name in self._group_names.items():
            if self.tree.exists(iid):
                self._group_open[group_name] = bool(self.tree.item(iid, "open"))
        self.tree.delete(*self.tree.get_children())
        self._group_names.clear()
        self._item_keys.clear()

        grouped: dict[str, list[Good]] = {}
        for g in self.c.goods.sorted_goods():
            grouped.setdefault(g.display_group, []).append(g)

        total_count = 0
        enabled_count = 0
        for group_name, items in grouped.items():
            group_iid = f"__group__|{group_name}"
            self._group_names[group_iid] = group_name
            on = sum(1 for g in items if g.enabled)
            total_count += len(items)
            enabled_count += on
            if on == len(items):
                group_check = "☑"
            elif on == 0:
                group_check = "☐"
            else:
                group_check = "⊟"
            is_open = self._group_open.get(group_name, True)
            self.tree.insert(
                "",
                "end",
                iid=group_iid,
                open=is_open,
                text=f"{group_name} ({on}/{len(items)})",
                values=(group_check, "", "", "", "", "", "", "", ""),
                tags=("group",),
            )
            for g in items:
                status, ok = self.template_status(g)
                how = ("名称（像素）" if g.category == "召唤兽" else
                       ("图标（像素）" if g.mode == "图标" else
                        "悬停 · " + ("OCR" if g.match != "glyph" else "逐字像素")))
                target = "不限" if g.target == 0 else str(g.target)
                if not g.enabled:
                    tags = ("disabled",)
                elif g.full:
                    tags = ("full",)
                elif not ok:
                    tags = ("missing",)
                else:
                    tags = ()
                item_iid = "|".join(g.key)
                self._item_keys[item_iid] = g.key
                self.tree.insert(
                    group_iid,
                    "end",
                    iid=item_iid,
                    text=g.name,
                    tags=tags,
                    values=(
                        "☑" if g.enabled else "☐",
                        g.alias or "—",
                        "是" if g.use_group_text else "否",
                        g.category,
                        how,
                        g.variant or "—",
                        f"{silver_to_wan_str(g.price)}万",
                        f"{g.collected} / {target}" + ("  已满" if g.full else ""),
                        status,
                    ),
                )

        self.goods_hint.configure(
            text=f"共 {total_count} 项，已勾选 {enabled_count} 项" if total_count else "还没有货物，点右上角“新增货物”"
        )
        self.refresh_shout_text()

    def _on_tree_click(self, event) -> str | None:
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        row_id = self.tree.identify_row(event.y)
        if region == "cell" and col == "#1" and row_id:
            self._toggle_row_check(row_id)
            return "break"
        return None

    def _on_tree_double_click(self, event) -> str | None:
        col = self.tree.identify_column(event.x)
        row_id = self.tree.identify_row(event.y)
        if col == "#1":
            return "break"
        if row_id in self._item_keys:
            self._edit()
            return "break"
        return None

    def _toggle_selected_check(self, _event=None) -> str:
        sel = self.tree.selection()
        if sel:
            self._toggle_row_check(sel[0])
        return "break"

    def _toggle_row_check(self, iid: str) -> None:
        if iid in self._group_names:
            group_name = self._group_names[iid]
            items = [g for g in self.c.goods.goods() if g.display_group == group_name]
            all_on = bool(items) and all(g.enabled for g in items)
            self.c.goods.set_group_enabled(group_name, not all_on)
        elif iid in self._item_keys:
            key = self._item_keys[iid]
            good = self.c.goods.get(*key)
            if good is None:
                return
            self.c.goods.set_enabled(*key, not good.enabled)
        else:
            return
        self.c.save()
        self.refresh_goods()

    def _check_all(self, enabled: bool) -> None:
        if not self.c.goods.goods():
            return
        self.c.goods.set_all_enabled(enabled)
        self.c.save()
        self.refresh_goods()

    def _selected(self) -> Good | None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在表格里选中一行", parent=self)
            return None
        key = self._item_keys.get(sel[0])
        if key is None:
            messagebox.showinfo("提示", "请先选中具体的货物行", parent=self)
            return None
        return self.c.goods.get(*key)

    def _edit(self) -> None:
        g = self._selected()
        if g is not None:
            GoodDialog(self, g)

    def _delete(self) -> None:
        g = self._selected()
        if g is not None and messagebox.askyesno("删除货物", f"确定删除“{g.name} {g.variant}”吗？", parent=self):
            self.c.goods.remove(*g.key)
            self.c.save()
            self.refresh_goods()

    def _reset(self) -> None:
        g = self._selected()
        if g is not None and messagebox.askyesno("清零", f"把“{g.name} {g.variant}”的已收数量清零？", parent=self):
            self.c.goods.reset_collected(*g.key)
            self.c.save()
            self.refresh_goods()

    def _export_excel(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="导出收货列表为 Excel",
            defaultextension=".xlsx",
            initialfile="收货列表.xlsx",
            filetypes=[("Excel 工作簿", "*.xlsx")],
        )
        if not path:
            return
        try:
            saved = self.c.export_excel(path)
        except (ControllerError, GoodsError, OSError, ValueError) as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        messagebox.showinfo("导出完成", f"已导出到：\n{saved}", parent=self)

    def _import_excel(self) -> None:
        if self.c.busy:
            messagebox.showwarning("无法导入", "有任务正在运行，请先停止后再导入 Excel", parent=self)
            return
        if self.c.goods.goods() and not messagebox.askyesno(
            "导入 Excel",
            "导入将覆盖当前收货列表（同名货物若表格中未填已收数量则保留原值），确定继续吗？",
            parent=self,
        ):
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="从 Excel 导入收货列表",
            filetypes=[("Excel 工作簿", "*.xlsx")],
        )
        if not path:
            return
        try:
            count = self.c.import_excel(path)
        except (ControllerError, GoodsError, OSError, ValueError) as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        self.refresh_goods()
        messagebox.showinfo("导入完成", f"已导入 {count} 项货物", parent=self)

    # ---- run page ---------------------------------------------------------------------------------------------
    def _run_page(self, page) -> None:
        self.title_row(page, "运行", "先刷新并选中左侧游戏窗口；后台模式窗口被完全挡住也能工作；Ctrl+Alt+F12 停止全部")
        body = ctk.CTkFrame(page, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=26, pady=(0, 20))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_window_panel(body)
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")

        self.window_label = ctk.CTkLabel(right, text="当前窗口：未选择（使用最前台窗口）", font=font(13, "bold"),
                                         text_color=TEXT, anchor="w")
        self.window_label.pack(fill="x", pady=(0, 6))
        client_card = ctk.CTkFrame(right, fg_color=PANEL2, corner_radius=14)
        client_card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(client_card, text="游戏服务器（时间服 / 畅玩服）", font=font(13), text_color=MUTED).pack(
            anchor="w", padx=22, pady=(12, 2))
        self.server_switch = ctk.CTkSegmentedButton(
            client_card, values=list(SERVER_LABELS.values()), font=font(13),
            selected_color=ACCENT, height=36, command=self._switch_client)
        self.server_switch.set(SERVER_LABELS[self.c.server])
        self.server_switch.pack(anchor="w", padx=22, pady=(0, 12))
        card = ctk.CTkFrame(right, fg_color=PANEL2, corner_radius=14)
        card.pack(fill="x", pady=8)
        ctk.CTkLabel(card, text="运行模式", font=font(13), text_color=MUTED).grid(row=0, column=0, sticky="w", padx=22, pady=(18, 2))
        self.mode = ctk.CTkSegmentedButton(card, values=list(MODES), font=font(13), selected_color=ACCENT, height=36)
        current = next((k for k, v in MODES.items() if v == self.c.settings.get("mode")), list(MODES)[0])
        self.mode.set(current)
        self.mode.grid(row=1, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 14))
        ctk.CTkLabel(card, text="单笔金额上限（全自动必填）", font=font(13), text_color=MUTED).grid(row=2, column=0, sticky="w", padx=22)
        ctk.CTkLabel(card, text="银两框最多位数", font=font(13), text_color=MUTED).grid(row=2, column=1, sticky="w", padx=22)
        self.max_total = ctk.CTkEntry(card, width=200, height=36, font=font(13), fg_color=BG, border_color=LINE)
        self.max_total.grid(row=3, column=0, sticky="w", padx=22, pady=(2, 20))
        self.max_total.insert(0, str(self.c.settings.get("max_total") or ""))
        self.max_digits = ctk.CTkEntry(card, width=120, height=36, font=font(13), fg_color=BG, border_color=LINE)
        self.max_digits.grid(row=3, column=1, sticky="w", padx=22, pady=(2, 20))
        self.max_digits.insert(0, str(self.c.settings.get("max_silver_digits") or ""))
        ctk.CTkLabel(card, text="交易品类", font=font(13), text_color=MUTED).grid(row=4, column=0, sticky="w", padx=22, pady=(0, 2))
        self.trade_kind = ctk.CTkSegmentedButton(card, values=list(TRADE_KINDS), font=font(13), selected_color=ACCENT, height=36)
        current_kind = next((k for k, v in TRADE_KINDS.items() if v == self.c.settings.get("trade_kind")), "物品和召唤兽")
        self.trade_kind.set(current_kind)
        self.trade_kind.grid(row=5, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 4))
        ctk.CTkLabel(card, text="只交易某一类时，另一类不读取、不算钱。", font=font(11), text_color=MUTED).grid(
            row=6, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 2))
        self.storage_auto = ctk.CTkCheckBox(card, text="背包满了自动存仓（≥17 格）", font=font(12),
                                            checkbox_width=18, checkbox_height=18)
        if self.c.settings.get("storage_threshold", 17):
            self.storage_auto.select()
        else:
            self.storage_auto.deselect()
        self.storage_auto.grid(row=7, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 4))
        self.bg_mode = ctk.CTkSwitch(card, text="后台运行（游戏窗口可以被完全挡住，不抢鼠标和键盘）",
                                     font=font(12), progress_color=ACCENT)
        self.bg_mode.select()
        self.bg_mode.grid(row=8, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 8))
        shout_row = ctk.CTkFrame(card, fg_color="transparent")
        shout_row.grid(row=9, column=0, columnspan=3, sticky="w", padx=22, pady=(0, 14))
        self.auto_shout = ctk.CTkSwitch(shout_row, text="定时自动喊话（非交易间隙）",
                                        font=font(12), progress_color=ACCENT)
        if self.c.settings.get("auto_shout", False):
            self.auto_shout.select()
        else:
            self.auto_shout.deselect()
        self.auto_shout.pack(side="left")
        ctk.CTkLabel(shout_row, text="间隔(秒)", font=font(12), text_color=MUTED).pack(side="left", padx=(14, 6))
        self.shout_interval = ctk.CTkEntry(shout_row, width=64, height=30, font=font(12), fg_color=BG, border_color=LINE)
        self.shout_interval.insert(0, str(self.c.settings.get("shout_interval_s", 30)))
        self.shout_interval.pack(side="left")
        ctk.CTkLabel(shout_row, text="+3~5秒抖动（各账号独立，在左侧编辑）", font=font(11), text_color=MUTED).pack(
            side="left", padx=(6, 0))
        self.go = ctk.CTkButton(right, text="开始运行", height=52, font=font(16, "bold"), fg_color=OK, hover_color="#26b07a",
                                text_color="#06251a", command=self._toggle)
        self.go.pack(fill="x", pady=(12, 8))
        self.store_btn = ctk.CTkButton(right, text="立即存仓", height=44, font=font(14), fg_color=PANEL2,
                                       hover_color=LINE, text_color=TEXT, command=self._store_now)
        self.store_btn.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(right, text="最近结果", font=font(14, "bold"), text_color=TEXT).pack(anchor="w", pady=(14, 4))
        self.results = ctk.CTkTextbox(right, fg_color=PANEL2, corner_radius=12, font=font(12), text_color=TEXT, height=160)
        self.results.pack(fill="both", expand=True, pady=(0, 0))
        self.results.configure(state="disabled")
        self._refresh_buttons()

    def _build_window_panel(self, parent) -> None:
        panel = ctk.CTkFrame(parent, fg_color=PANEL2, width=280, corner_radius=14)
        panel.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        panel.grid_propagate(False)
        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(12, 4))
        ctk.CTkLabel(head, text="游戏窗口", font=font(13, "bold"), text_color=TEXT).pack(side="left")
        ctk.CTkButton(head, text="刷新", width=52, height=26, font=font(11), fg_color=LINE, hover_color=ACCENT,
                      command=self.refresh_windows).pack(side="right")
        self.win_hint = ctk.CTkLabel(panel, text="点“刷新”列出所有已登录的游戏窗口",
                                     font=font(11), text_color=MUTED, wraplength=250, justify="left")
        self.win_hint.pack(anchor="w", padx=12)
        self.win_list = ctk.CTkScrollableFrame(panel, fg_color="transparent", height=300)
        self.win_list.pack(fill="both", expand=True, padx=8, pady=(6, 6))
        allbar = ctk.CTkFrame(panel, fg_color="transparent")
        allbar.pack(fill="x", padx=10, pady=(0, 10))
        ctk.CTkButton(allbar, text="全部开始", height=32, font=font(12), fg_color=OK, hover_color="#26b07a",
                      text_color="#06251a", command=self._start_all_windows).pack(side="left", fill="x", expand=True,
                                                                                  padx=(0, 4))
        ctk.CTkButton(allbar, text="全部停止", height=32, font=font(12), fg_color=BAD, hover_color="#c9453e",
                      command=self._stop_all_windows).pack(side="left", fill="x", expand=True, padx=(4, 0))

    # ---- servers ----------------------------------------------------------------------------------------------
    def _update_server_note(self) -> None:
        self.server_note.configure(
            text=f"当前区服：{self.c.current_server} · {SERVER_LABELS[self.c.server]}")

    def _switch_client(self, label: str) -> None:
        key = next((k for k, v in SERVER_LABELS.items() if v == label), None)
        if key is None:
            return
        try:
            self.c.switch_server(key)
        except ControllerError as exc:
            messagebox.showwarning("无法切换服务器", str(exc), parent=self)
            self.server_switch.set(SERVER_LABELS[self.c.server])
            return
        self._sync_server_picker()
        self._load_shout_prefix()
        self._update_server_note()
        self.refresh_goods()
        self.refresh_shout_text()
        self._refresh_buttons()

    def _sync_server_picker(self, selected: str | None = None) -> None:
        values = self.c.list_servers()
        self.server_picker.configure(values=values)
        chosen = selected or self.c.current_server
        if chosen in values:
            self.server_picker.set(chosen)

    def _on_server_change(self, server: str) -> None:
        name = (server or "").strip()
        if not name:
            return
        self.c.select_server(name)
        self._sync_server_picker(name)
        self._load_shout_prefix()
        self._update_server_note()
        self.refresh_goods()

    def _new_server(self) -> None:
        name = simpledialog.askstring(
            "新建区服",
            "区服名称（与游戏窗口标题里的区服一致，例如 山东5区[威海卫]）：",
            parent=self,
        )
        if name is None or not name.strip():
            return
        name = name.strip()
        try:
            self.c.ensure_server(name)
        except (ValueError, OSError) as exc:
            messagebox.showerror("新建区服失败", str(exc), parent=self)
            return
        self._on_server_change(name)

    def _copy_server_goods(self) -> None:
        target = self.c.current_server
        options = [s for s in self.c.list_servers() if s != target]
        if not options:
            messagebox.showinfo("复制清单", "还没有别的区服可以复制。", parent=self)
            return
        source = simpledialog.askstring(
            "复制清单",
            f"把哪个区服的货物清单复制到“{target}”？\n可选：\n" + "\n".join(options),
            parent=self,
        )
        if source is None:
            return
        source = source.strip()
        if source not in options:
            messagebox.showwarning("复制清单", f"没有这个区服：{source}", parent=self)
            return
        if not messagebox.askyesno("复制清单", f"用“{source}”的清单覆盖“{target}”（已收数量清零），确定吗？",
                                   parent=self):
            return
        try:
            count = self.c.copy_goods_from_server(source, target)
        except ControllerError as exc:
            messagebox.showerror("复制清单失败", str(exc), parent=self)
            return
        self.refresh_goods()
        messagebox.showinfo("复制完成", f"已从“{source}”复制 {count} 项货物到“{target}”。", parent=self)

    # ---- window list & per-window controls --------------------------------------------------------------------
    def refresh_windows(self) -> None:
        infos = self.c.scan_windows()
        for child in list(self.win_list.winfo_children()):
            child.destroy()
        self._win_cards = {}
        self._log_label_to_hwnd = {}
        for info in infos:
            card = ctk.CTkButton(self.win_list, text=info.label, anchor="w", height=40, font=font(12),
                                 fg_color=PANEL, hover_color=LINE, text_color=TEXT,
                                 command=lambda h=info.hwnd: self._select_window(h))
            card.pack(fill="x", pady=3)
            self._win_cards[info.hwnd] = card
            self._log_label_to_hwnd[info.label] = info.hwnd
        self.win_hint.configure(
            text=f"共 {len(infos)} 个游戏窗口" if infos else "没有找到游戏窗口：请先打开游戏并登录")
        self._sync_log_filter()
        if infos:
            keep = self._selected_hwnd if self._selected_hwnd in self._win_cards else infos[0].hwnd
            self._select_window(keep)
        else:
            self._selected_hwnd = None
            self.window_label.configure(text="当前窗口：未选择（使用最前台窗口）")
            self._load_shout_prefix()
            self.refresh_shout_text()
            self._refresh_buttons()

    def _select_window(self, hwnd: int) -> None:
        previous = self._selected_hwnd
        if previous is not None and previous != hwnd:
            self._on_shout_box_edited()
            if previous in self._win_cards:
                self._save_window_settings(previous, quiet=True)
        self._selected_hwnd = hwnd
        info = self.c.window_info(hwnd)
        self._apply_config(self.c.window_config(hwnd))
        self._load_shout_prefix()
        self.refresh_shout_text()
        self.window_label.configure(
            text=f"当前窗口：{info.label}（区服：{info.server}）" if info else f"当前窗口：{hwnd:#x}")
        for h, card in self._win_cards.items():
            card.configure(fg_color=ACCENT if h == hwnd else PANEL,
                           text_color="#ffffff" if h == hwnd else TEXT)
        self._update_window_card(hwnd)
        self._sync_log_filter()
        self._set_text(self.results, "\n".join(self.c.window_results(hwnd)), max_lines=_MAX_RESULT_BOX_LINES)
        self._refresh_buttons()

    def _apply_config(self, cfg: dict) -> None:
        mode = str(cfg.get("mode", "observe"))
        self.mode.set(next((k for k, v in MODES.items() if v == mode), list(MODES)[0]))
        self._set_entry(self.max_total, "" if cfg.get("max_total") in (None, "") else str(cfg.get("max_total")))
        self._set_entry(self.max_digits, str(cfg.get("max_silver_digits", 6)))
        kind = str(cfg.get("trade_kind", "both"))
        self.trade_kind.set(next((k for k, v in TRADE_KINDS.items() if v == kind), "物品和召唤兽"))
        self.storage_auto.select() if cfg.get("storage_threshold", 17) else self.storage_auto.deselect()
        self.bg_mode.select() if cfg.get("background", True) else self.bg_mode.deselect()
        self.auto_shout.select() if cfg.get("auto_shout", False) else self.auto_shout.deselect()
        interval = cfg.get("shout_interval_s", 30)
        self._set_entry(self.shout_interval, str(int(interval) if float(interval).is_integer() else interval))

    @staticmethod
    def _set_entry(entry, text: str) -> None:
        entry.delete(0, "end")
        if text:
            entry.insert(0, text)

    def _save_window_settings(self, hwnd: int, *, mode: str | None = None, quiet: bool = False) -> None:
        try:
            self.c.save_window_config(
                hwnd,
                mode=mode or MODES[self.mode.get()],
                max_total=self._int_or_none(self.max_total, "单笔金额上限"),
                max_silver_digits=self._int_or_none(self.max_digits, "银两框位数"),
                trade_kind=TRADE_KINDS[self.trade_kind.get()],
                storage_threshold=17 if self.storage_auto.get() else 0,
                background=bool(self.bg_mode.get()),
                auto_shout=bool(self.auto_shout.get()),
                shout_interval_s=self._pos_int_or_default(self.shout_interval, "喊话间隔", 30),
            )
        except ControllerError:
            if not quiet:
                raise

    def _pos_int_or_default(self, entry, label: str, default: int) -> int:
        text = entry.get().strip()
        if not text:
            return default
        if not text.isdigit() or int(text) < 1:
            raise ControllerError(f"{label}必须是正整数")
        return int(text)

    def _int_or_none(self, entry, label: str) -> int | None:
        text = entry.get().strip()
        if not text:
            return None
        if not text.isdigit() or int(text) < 1:
            raise ControllerError(f"{label}必须是正整数")
        return int(text)

    def _toggle(self) -> None:
        try:
            hwnd = self._selected_hwnd
            if hwnd is not None and self.c.window_busy(hwnd):
                self.c.stop_window(hwnd)
                self.go.configure(text="正在停止……")
                return
            if hwnd is None and self.c.running:
                self.c.stop()
                self.go.configure(text="正在停止……")
                return
            mode = MODES[self.mode.get()]
            self._on_shout_box_edited()
            if hwnd is not None:
                self._save_window_settings(hwnd, mode=mode)
                self.c.start_window(hwnd, mode)
                return
            self.c.save_settings(mode=mode, max_total=self._int_or_none(self.max_total, "单笔金额上限"),
                                 max_silver_digits=self._int_or_none(self.max_digits, "银两框位数"),
                                 trade_kind=TRADE_KINDS[self.trade_kind.get()],
                                 storage_threshold=17 if self.storage_auto.get() else 0,
                                 auto_shout=bool(self.auto_shout.get()),
                                 shout_interval_s=self._pos_int_or_default(self.shout_interval, "喊话间隔", 30))
            self.c.save_shout_prefix(self.shout_prefix.get())
            self.c.save()
            self.c.start(mode)
        except ControllerError as exc:
            messagebox.showwarning("无法开始", str(exc), parent=self)

    def _store_now(self) -> None:
        try:
            hwnd = self._selected_hwnd
            if hwnd is not None:
                self._save_window_settings(hwnd)
                self.c.store_window_now(hwnd)
                return
            self.c.save_settings(max_total=self._int_or_none(self.max_total, "单笔金额上限"),
                                 max_silver_digits=self._int_or_none(self.max_digits, "银两框位数"),
                                 trade_kind=TRADE_KINDS[self.trade_kind.get()])
            self.c.save_shout_prefix(self.shout_prefix.get())
            self.c.store_now()
        except ControllerError as exc:
            messagebox.showwarning("无法存仓", str(exc), parent=self)

    def _start_all_windows(self) -> None:
        if not self._win_cards:
            self.refresh_windows()
        if not self._win_cards:
            messagebox.showinfo("全部开始", "没有找到游戏窗口。", parent=self)
            return
        self._on_shout_box_edited()
        if self._selected_hwnd is not None and self._selected_hwnd in self._win_cards:
            try:
                self._save_window_settings(self._selected_hwnd)
            except ControllerError as exc:
                messagebox.showwarning("无法开始", str(exc), parent=self)
                return
        started, errors = self.c.start_all_windows()
        if errors:
            lines = []
            for hwnd, message in errors.items():
                info = self.c.window_info(hwnd)
                lines.append(f"{info.label if info else hex(hwnd)}：{message}")
            messagebox.showwarning("部分窗口没有开始", "\n".join(lines), parent=self)
        elif not started:
            messagebox.showinfo("全部开始", "所有窗口都已经在运行。", parent=self)

    def _stop_all_windows(self) -> None:
        stopped = self.c.stop_all_windows()
        self._refresh_buttons()
        if stopped and self.c.busy:
            self.go.configure(text="正在停止……")

    def _refresh_buttons(self) -> None:
        hwnd = self._selected_hwnd
        busy = self.c.window_busy(hwnd) if hwnd is not None else self.c.running
        any_busy = self.c.busy
        self.state_dot.configure(
            text="● 运行中" if self.c.running else ("● 忙碌" if any_busy else "● 空闲"),
            text_color=OK if self.c.running else (ACCENT if any_busy else MUTED),
        )
        self.go.configure(text="停止" if busy else "开始运行",
                          fg_color=BAD if busy else OK,
                          hover_color="#c9453e" if busy else "#26b07a",
                          text_color="#ffffff" if busy else "#06251a")
        self.store_btn.configure(state="disabled" if any_busy else "normal")
        self.import_btn.configure(state="disabled" if any_busy else "normal")
        if hasattr(self, "digits_btn"):
            self.digits_btn.configure(state="disabled" if any_busy else "normal")
        if hasattr(self, "server_switch"):
            self.server_switch.configure(state="disabled" if any_busy else "normal")

    # ---- log page ---------------------------------------------------------------------------------------------
    def _log_page(self, page) -> None:
        row = self.title_row(
            page,
            "日志",
            f"运行和采集过程的记录（界面保留最近 {_MAX_LOG_BOX_LINES} 条，关键日志自动保存至 logs/events/）",
        )
        ctk.CTkButton(row, text="清空", width=80, height=32, fg_color=PANEL2, hover_color=LINE,
                      command=lambda: self._set_text(self.log_box, "")).pack(side="right")
        self.log_filter = ctk.CTkOptionMenu(row, values=["全部窗口"], width=230, height=32, font=font(12),
                                            fg_color=PANEL2, button_color=LINE, button_hover_color=ACCENT,
                                            command=self._on_log_filter)
        self.log_filter.pack(side="right", padx=(0, 10))
        self.log_box = ctk.CTkTextbox(page, fg_color=PANEL2, corner_radius=12, font=ctk.CTkFont(family="Consolas", size=12),
                                      text_color=TEXT)
        self.log_box.pack(fill="both", expand=True, padx=26, pady=(8, 20))
        self.log_box.configure(state="disabled")

    def _sync_log_filter(self) -> None:
        if not hasattr(self, "log_filter"):
            return
        labels = [info.label for info in self.c.windows()]
        self._log_label_to_hwnd = {info.label: info.hwnd for info in self.c.windows()}
        current = self.log_filter.get()
        values = ["全部窗口"] + labels
        self.log_filter.configure(values=values)
        if current not in values:
            self.log_filter.set("全部窗口")
            self._log_filter_hwnd = None

    def _on_log_filter(self, label: str) -> None:
        self._log_filter_hwnd = None if label == "全部窗口" else self._log_label_to_hwnd.get(label)
        self._rebuild_log_view()

    def _rebuild_log_view(self) -> None:
        hwnd = self._log_filter_hwnd
        if hwnd is None:
            lines = self.c.all_logs()
        else:
            info = self.c.window_info(hwnd)
            label = info.label if info else f"{hwnd:#x}"
            lines = [f"[{label}] {text}" for text in self.c.window_logs(hwnd)]
        self._set_text(self.log_box, "\n".join(lines), max_lines=_MAX_LOG_BOX_LINES)

    @staticmethod
    def _trim_box(box, max_lines: int) -> None:
        if max_lines <= 0:
            return
        try:
            total = int(str(box.index("end-1c")).split(".")[0])
        except (ValueError, AttributeError):
            return
        # Trailing newline adds one empty final line in Tk Text widgets.
        excess = total - (max_lines + 1)
        if excess > 0:
            box.delete("1.0", f"{excess + 1}.0")

    @classmethod
    def _set_text(cls, box, text: str, *, max_lines: int | None = None) -> None:
        if max_lines is not None and max_lines > 0 and text:
            parts = text.splitlines()
            if len(parts) > max_lines:
                text = "\n".join(parts[-max_lines:])
        box.configure(state="normal")
        box.delete("1.0", "end")
        if text:
            box.insert("1.0", text + "\n")
        box.configure(state="disabled")

    @classmethod
    def _append(cls, box, line: str, *, max_lines: int | None = None) -> None:
        box.configure(state="normal")
        box.insert("end", line + "\n")
        if max_lines is not None:
            cls._trim_box(box, max_lines)
        box.see("end")
        box.configure(state="disabled")

    # ---- events -----------------------------------------------------------------------------------------------
    def _poll(self) -> None:
        try:
            while True:
                kind, value = self.c.events.get_nowait()
                if kind == "log":
                    self._append(self.log_box, value, max_lines=_MAX_LOG_BOX_LINES)
                    if "本笔结果" in value or "喊话" in value:
                        self._append(self.results, value, max_lines=_MAX_RESULT_BOX_LINES)
                    if self.log_listener is not None:
                        self.log_listener(value)
                elif kind == "win_log":
                    hwnd, text = value
                    info = self.c.window_info(hwnd)
                    label = info.label if info else f"{hwnd:#x}"
                    if self._log_filter_hwnd in (None, hwnd):
                        self._append(self.log_box, f"[{label}] {text}", max_lines=_MAX_LOG_BOX_LINES)
                    if self._selected_hwnd in (None, hwnd) and any(
                        tag in text for tag in ("本笔结果", "存仓", "失败", "出错", "开始", "停止")
                    ):
                        self._append(self.results, text, max_lines=_MAX_RESULT_BOX_LINES)
                    if self.log_listener is not None:
                        self.log_listener(text)
                elif kind == "win_state":
                    hwnd, _state = value
                    self._update_window_card(hwnd)
                    self._refresh_buttons()
                    if _state == "idle":
                        self.refresh_goods()
                elif kind == "goods":
                    self.refresh_goods()
                elif kind == "state":
                    self._set_state(value)
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _update_window_card(self, hwnd: int) -> None:
        card = self._win_cards.get(hwnd)
        if card is None:
            return
        info = self.c.window_info(hwnd)
        label = info.label if info else f"{hwnd:#x}"
        state = self.c.window_state(hwnd)
        suffix = {"idle": "", "running": "　▶ 运行中", "storing": "　▶ 存仓中"}.get(state, f"　{state}")
        card.configure(text=f"{label}{suffix}")

    def _set_state(self, state: str) -> None:
        text, color = {"running": ("● 运行中", OK), "working": ("● 采集中", ACCENT),
                       "storing": ("● 存仓中", ACCENT)}.get(state, ("● 空闲", MUTED))
        self.state_dot.configure(text=text, text_color=color)
        self.go.configure(text="停止" if state == "running" else "开始运行",
                          fg_color=BAD if state == "running" else OK, hover_color="#c9453e" if state == "running" else "#26b07a",
                          text_color="#ffffff" if state == "running" else "#06251a")
        self.store_btn.configure(state="normal" if state == "idle" else "disabled")
        self.import_btn.configure(state="normal" if state == "idle" else "disabled")
        if hasattr(self, "digits_btn"):
            self.digits_btn.configure(state="normal" if state == "idle" else "disabled")
        if hasattr(self, "server_switch"):
            self.server_switch.configure(state="normal" if state == "idle" else "disabled")
        if state == "idle":
            self.refresh_goods()

    def _close(self) -> None:
        self._save_shout_prefix()
        if self.c.busy:
            self.c._stop.set()
            self.c.stop_all_windows()
            self.c.wait_stopped(timeout=1.5)
        self.destroy()


class GoodDialog(ctk.CTkToplevel):
    """Add or edit one goods row, with the collection buttons for its templates."""

    def __init__(self, app: App, good: Good | None) -> None:
        super().__init__(app)
        self.app, self.original = app, good
        # Collect from the window selected in the run page (background, no foreground needed).
        self.hwnd = getattr(app, "_selected_hwnd", None)
        self.title("编辑货物" if good else "新增货物")
        self.geometry("580x740")
        self.minsize(520, 560)
        self.configure(fg_color=PANEL)
        self.transient(app)
        self.after(150, self.grab_set)
        ctk.CTkLabel(self, text="编辑货物" if good else "新增货物", font=font(20, "bold"), text_color=TEXT).pack(
            anchor="w", padx=28, pady=(18, 8)
        )

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=28, pady=14)
        ctk.CTkButton(foot, text="保存", height=40, width=140, font=font(14, "bold"), fg_color=ACCENT,
                      command=self._save).pack(side="right")
        ctk.CTkButton(foot, text="取消", height=40, width=100, font=font(13), fg_color=PANEL2, hover_color=LINE,
                      command=self.destroy).pack(side="right", padx=10)

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=16, pady=(0, 4))
        pad = {"padx": 12}

        self.category = ctk.CTkSegmentedButton(self.body, values=["物品", "召唤兽"], font=font(13), selected_color=ACCENT,
                                               command=lambda _v: self._layout())
        self.category.set(good.category if good else "物品")
        self.category.pack(fill="x", pady=4, **pad)

        ctk.CTkLabel(self.body, text="货物分类", font=font(13), text_color=MUTED).pack(anchor="w", pady=(10, 0), **pad)
        self.group_entry = ctk.CTkComboBox(
            self.body,
            height=36,
            font=font(13),
            fg_color=BG,
            border_color=LINE,
            button_color=LINE,
            button_hover_color=ACCENT,
            values=app.c.goods.groups(),
            state="normal",
        )
        self.group_entry.pack(fill="x", pady=(2, 0), **pad)
        self.group_entry.set(good.group if good else "")

        self.name_entry = self._field("名称", good.name if good else "", "和游戏里一致，例如 魔兽要诀")
        self.alias_entry = self._field("货物别名", good.alias if good else "", "喊话文本用的简称，如 C66；留空默认用变体或名称")
        self.use_group_text = ctk.CTkCheckBox(
            self.body,
            text="按分类名输出喊话文本（同分类只输出一次）",
            font=font(13),
            checkbox_width=18,
            checkbox_height=18,
        )
        if good and good.use_group_text:
            self.use_group_text.select()
        self.use_group_text.pack(anchor="w", pady=(10, 4), **pad)

        self.hover = ctk.CTkSwitch(self.body, text="需要悬停识别（同一个图标有多种，靠提示框文字区分）", font=font(13),
                                   progress_color=ACCENT, command=self._layout)
        self.hover.pack(anchor="w", pady=(10, 4), **pad)
        if good and good.mode == "悬停":
            self.hover.select()
        self.match = ctk.CTkSegmentedButton(self.body, values=list(MATCH_LABELS), font=font(13), selected_color=ACCENT)
        self.match.set(next((k for k, v in MATCH_LABELS.items() if good and v == good.match), "OCR 文字识别"))
        self.variant = self._field("变体（提示框里的文字）", good.variant if good else "",
                                   "例如 否定信仰；多段用 · 分隔，如 火·魔力")
        self.price = self._field(
            "收购单价（万）",
            silver_to_wan_str(good.price) if good else "",
            "单位：万，例如 3 表示 30000，0.5 表示 5000",
        )
        self.target = self._field("累计收购数量", str(good.target) if good else "0", "收够这个数量就不再收；0 = 不限")
        self.slot_label = ctk.CTkLabel(self.body, text="", font=font(13, "bold"), text_color=TEXT, wraplength=500, justify="left")
        self.slot_label.pack(anchor="w", pady=(14, 4), **pad)
        self.slot = ctk.CTkSegmentedButton(self.body, values=["自动", "第 1 格", "第 2 格", "第 3 格"], font=font(13), selected_color=ACCENT)
        self.slot.set("自动")
        self.slot.pack(fill="x", **pad)
        self.collect_btn = ctk.CTkButton(self.body, text="采集图标", height=36, font=font(13), fg_color=PANEL2, hover_color=LINE,
                                         command=self._collect_main)
        self.collect_btn.pack(fill="x", pady=(8, 2), **pad)
        self.line = ctk.CTkEntry(self.body, height=36, font=font(13), fg_color=BG, border_color=LINE,
                                 placeholder_text="提示框最后一行的完整文字，如 五行：火，属性：魔力")
        self.line.pack(fill="x", pady=(8, 2), **pad)
        self.text_btn = ctk.CTkButton(self.body, text="采集字模（悬停并记住这行文字的每个字）", height=36, font=font(13),
                                      fg_color=PANEL2, hover_color=LINE, command=self._collect_text)
        self.text_btn.pack(fill="x", pady=(2, 2), **pad)
        self.note = ctk.CTkLabel(self.body, text="", font=font(12), text_color=MUTED, wraplength=500, justify="left")
        self.note.pack(anchor="w", pady=(8, 2), **pad)
        self._layout()
        app.log_listener = self._on_log
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _field(self, label: str, value: str, hint: str) -> ctk.CTkEntry:
        ctk.CTkLabel(self.body, text=label, font=font(13), text_color=MUTED).pack(anchor="w", padx=12, pady=(10, 0))
        entry = ctk.CTkEntry(self.body, height=36, font=font(13), fg_color=BG, border_color=LINE, placeholder_text=hint)
        entry.pack(fill="x", padx=12, pady=(2, 0))
        if value:
            entry.insert(0, value)
        return entry

    def _layout(self) -> None:
        item = self.category.get() == "物品"
        hover = item and bool(self.hover.get())
        glyph = hover and MATCH_LABELS[self.match.get()] == "glyph"
        for widget, show in ((self.hover, item), (self.match, hover)):
            widget.pack_forget() if not show else None
        if item:
            self.hover.pack(anchor="w", pady=(10, 4), padx=12, after=self.use_group_text)
        if hover:
            self.match.pack(fill="x", padx=12, pady=4, after=self.hover)
        self.variant.configure(state="normal" if hover else "disabled")
        self.line.configure(state="normal" if glyph else "disabled")
        self.text_btn.configure(state="normal" if glyph else "disabled")
        self.collect_btn.configure(text="采集图标" if item else "采集召唤兽名称")
        unit = "格" if item else "行"
        self.slot.configure(values=["自动"] + [f"第 {n} {unit}" for n in (1, 2, 3)])
        self.slot.set("自动")
        self.slot_label.configure(text=("采集模板：让对方把物品放进交易窗口，点下面的按钮，程序自己找格子。"
                                        "一个物品只采集一次，它的所有变体共用。" if item else
                                        "采集模板：让对方把召唤兽放进去，并把交易窗口切到“召唤兽”页，点下面的按钮。")
                                  + ("\n采集目标：运行页选中的游戏窗口（后台采集，不用切到最前）" if self.hwnd else
                                     "\n采集目标：最前台游戏窗口（请先把游戏窗口点到最前）"))

    def _slot_index(self) -> int | None:
        """The slot the operator forced, or None for "自动" (the program finds the one to collect)."""
        text = self.slot.get()
        return int(text.split()[1]) - 1 if text and text != "自动" else None

    def _on_log(self, text: str) -> None:
        self.note.configure(text=text, text_color=BAD if text.startswith(("失败", "出错")) else OK)

    def _good_name(self) -> str:
        name = self.name_entry.get().strip()
        if not name:
            raise ControllerError("请先填写名称")
        return name

    def _collect_main(self) -> None:
        try:
            if self.category.get() == "物品":
                self.app.c.collect_icon(self._good_name(), self._slot_index(), hwnd=self.hwnd)
            else:
                self.app.c.collect_summon(self._good_name(), self._slot_index(), hwnd=self.hwnd)
            self.note.configure(
                text="正在采集……（后台采集不用切换窗口）" if self.hwnd else "正在采集……请把游戏窗口点到最前",
                text_color=MUTED)
        except ControllerError as exc:
            self.note.configure(text=str(exc), text_color=BAD)

    def _collect_text(self) -> None:
        try:
            line = self.line.get().strip()
            if not line:
                raise ControllerError("请填写提示框最后一行的完整文字")
            self.app.c.collect_text(self._good_name(), line, self._slot_index(), hwnd=self.hwnd)
            self.note.configure(
                text="正在采集字模……（后台采集不用切换窗口）" if self.hwnd else "正在采集字模……请把游戏窗口点到最前",
                text_color=MUTED)
        except ControllerError as exc:
            self.note.configure(text=str(exc), text_color=BAD)

    def _save(self) -> None:
        try:
            category = self.category.get()
            hover = category == "物品" and bool(self.hover.get())
            price_text, target = self.price.get().strip(), self.target.get().strip() or "0"
            if not target.isdigit():
                raise ControllerError("累计收购数量必须是整数")
            price = parse_wan_to_silver(price_text, "收购单价（万）")
            good = Good(
                category,
                self._good_name(),
                "名称" if category == "召唤兽" else ("悬停" if hover else "图标"),
                self.variant.get().strip() if hover else "",
                price,
                target=int(target),
                match=MATCH_LABELS[self.match.get()] if hover else "",
                group=self.group_entry.get().strip(),
                alias=self.alias_entry.get().strip(),
                use_group_text=bool(self.use_group_text.get()),
                enabled=self.original.enabled if self.original is not None else True,
            )
            if self.original is not None:
                if self.original.key == good.key:
                    good.collected = self.original.collected
                self.app.c.goods.replace_item(self.original.key, good)
            else:
                self.app.c.goods.upsert(good)
            self.app.c.save()
        except (ControllerError, GoodsError) as exc:
            self.note.configure(text=str(exc), text_color=BAD)
            return
        self.app.log_listener = None
        self.app.refresh_goods()
        self.destroy()


class DigitsDialog(ctk.CTkToplevel):
    """Enrol 0–9 digit glyphs from one silver or quantity box into the current client's data dir."""

    def __init__(self, app: App) -> None:
        super().__init__(app)
        self.app = app
        # Collect from the window selected in the run page (background, no foreground needed).
        self.hwnd = getattr(app, "_selected_hwnd", None)
        self.title("采集数字字模")
        self.geometry("580x500")
        self.minsize(520, 460)
        self.configure(fg_color=PANEL)
        self.transient(app)
        self.after(150, self.grab_set)
        ctk.CTkLabel(self, text="采集数字字模", font=font(20, "bold"), text_color=TEXT).pack(
            anchor="w", padx=28, pady=(18, 4))
        self.server_note = ctk.CTkLabel(
            self, text=f"保存到：{SERVER_LABELS[self.app.c.server]} 的字模库（qty 与 silver 各自都需要 0–9 全部数字）",
            font=font(12), text_color=MUTED)
        self.server_note.pack(anchor="w", padx=28)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=4)

        ctk.CTkLabel(body, text="从哪个框采集", font=font(13), text_color=MUTED).pack(
            anchor="w", padx=12, pady=(8, 4))
        self.font = ctk.CTkSegmentedButton(body, values=["银两框（己方）", "数量框（对方物品）"], font=font(13),
                                           selected_color=ACCENT, command=lambda _v: self._layout())
        self.font.set("银两框（己方）")
        self.font.pack(fill="x", padx=12)

        self.slot_box = ctk.CTkFrame(body, fg_color="transparent")
        self.slot_box.pack(fill="x", padx=12, pady=(10, 0))
        self.slot_label = ctk.CTkLabel(self.slot_box, text="数量框是对方物品的第几格", font=font(13), text_color=MUTED)
        self.slot = ctk.CTkSegmentedButton(self.slot_box, values=["第 1 格", "第 2 格", "第 3 格"],
                                           font=font(13), selected_color=ACCENT)
        self.slot.set("第 1 格")

        ctk.CTkLabel(body, text="框里要显示的数字", font=font(13), text_color=MUTED).pack(
            anchor="w", padx=12, pady=(12, 4))
        self.text = ctk.CTkEntry(body, height=36, font=font(13), fg_color=BG, border_color=LINE)
        self.text.insert(0, "1234567890")
        self.text.pack(fill="x", padx=12)

        self.hint = ctk.CTkLabel(body, text="", font=font(12), text_color=MUTED, wraplength=470, justify="left")
        self.hint.pack(anchor="w", padx=12, pady=(10, 0))
        self.note = ctk.CTkLabel(body, text="", font=font(12), text_color=MUTED, wraplength=470, justify="left")
        self.note.pack(anchor="w", padx=12, pady=(4, 0))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=28, pady=14)
        ctk.CTkButton(foot, text="开始采集", height=40, width=140, font=font(14, "bold"), fg_color=ACCENT,
                      command=self._start).pack(side="right")
        ctk.CTkButton(foot, text="关闭", height=40, width=100, font=font(13), fg_color=PANEL2, hover_color=LINE,
                      command=self.destroy).pack(side="right", padx=10)
        self._layout()
        app.log_listener = self._on_log

    def _layout(self) -> None:
        silver = self.font.get() == "银两框（己方）"
        if silver:
            self.slot_label.pack_forget()
            self.slot.pack_forget()
        else:
            self.slot_label.pack(anchor="w")
            self.slot.pack(fill="x", pady=(4, 0))
        self.hint.configure(text=(
            "程序会自动点进己方银两框、清空原来的数字，逐个输入上面包含的数字并分别读取字形"
            "（避免相邻数字粘连或超过位数上限）。默认的 1234567890 点一次即可自动录全 0–9；"
            "银两框会隐藏开头的 0，所以不要以 0 开头（单独补录 0 请填 10）。"
            if silver else
            "先让对方把物品放到交易窗口对应的格子，并把数量显示成上面这个数字（程序只读取，不会改动）。"
            "数量框一次通常只显示 1–3 位，可以分多次把 0–9 录全。")
            + ("\n采集目标：运行页选中的游戏窗口（后台采集，不用切到最前）"
               "。请确认交易窗口已经打开，并且游戏当前显示的标签页就是交易窗口所在的那个号，窗口不要最小化。"
               if self.hwnd else
               "\n采集目标：最前台游戏窗口（请先把游戏窗口点到最前，并保持交易窗口打开）"))

    def _start(self) -> None:
        silver = self.font.get() == "银两框（己方）"
        font = "silver" if silver else "qty"
        box = "silver" if silver else f"qty:{int(self.slot.get().split()[1]) - 1}"
        try:
            self.app.c.collect_digits(font, box, self.text.get().strip(), hwnd=self.hwnd)
        except ControllerError as exc:
            self.note.configure(text=str(exc), text_color=BAD)
            return
        self.note.configure(
            text="正在采集……（后台采集不用切换窗口）" if self.hwnd else "正在采集……请把游戏窗口点到最前",
            text_color=MUTED)

    def _on_log(self, text: str) -> None:
        self.note.configure(text=text, text_color=BAD if text.startswith(("失败", "出错")) else OK)

    def destroy(self) -> None:
        if self.app.log_listener is self._on_log:
            self.app.log_listener = None
        super().destroy()
