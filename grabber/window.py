"""Main window, Settings, and the county dropdown."""

# Every dropdown, so a mouse release that lands off the button can still
# clear that button's "this click already counted" flag.
_choice_menus = []
_choice_release_bound = False


def _clear_choice_presses(event):
    """A release anywhere ends the click that opened or chose a row.

    The button only hears the release when the pointer is still on it. The
    mouse-up still belongs to that click. It must not toggle the menu again.
    """
    for menu in _choice_menus:
        menu._finish_press(event, park=False)
    try:
        if not _settings_is_open():
            return
    except NameError:
        return
    widget = getattr(event, "widget", None)
    try:
        if _widget_is_choice_button(widget) or _click_is_in_open_choice(widget):
            return
    except (NameError, tk.TclError):
        return
    # The press already did its job. Parking focus now, not in the press,
    # keeps the next dropdown click from being used only to move focus.
    _focus_settings_card()


class ChoiceMenu:
    """Dropdown that stays open while results are drawn.

    A native macOS menu closes when the results window changes. This list is
    its own window, with the same hover, current-item, and type-ahead behavior.
    """

    _HOVER_BG = "#d4e6f8"
    _HOVER_FG = "#000000"
    _SELECTED_BG = "#0a6bcb"
    _SELECTED_FG = "#ffffff"
    _TYPE_TIMEOUT = 0.8

    def __init__(self, parent, variable, values, width):
        self.variable = variable
        self.values = list(values)
        self._min_width = int(width)
        # Keep this pixel/character width for the life of the control so
        # Countrywide's empty county list does not shrink the row.
        self._button_width = self._width_for(self.values)
        self.button = tk.Menubutton(
            parent,
            width=self._button_width,
            font=("Arial", 12),
            anchor="w",
            indicatoron=True,
            takefocus=0,
        )
        self.panel = None
        self.listbox = None
        self._spot = None
        self._placing = False
        self._reveal = False
        self._hover = None
        self._cursor = None
        self._from_keys = False
        self._typed = ""
        self._typed_at = 0.0
        self._focus_before = None
        self._keyed = []
        self._enabled = True
        self._sync_button()
        self.variable.trace_add("write", self._sync_button)
        # One physical click toggles once. Copies of that click arrive when
        # the list window appears. They must not open the list and then close it.
        self._phase = "up"
        self._opening = False
        self._sealed = False
        self._seal_token = 0
        self._press_time = None
        self._press_serial = None
        self._up_time = None
        self._row_chosen = False
        self._pointer_job = None
        self._pointer_xy = None
        _choice_menus.append(self)
        global _choice_release_bound
        if not _choice_release_bound:
            _choice_release_bound = True
            root.bind_all("<ButtonRelease-1>", _clear_choice_presses, add="+")
        self.button.bind("<Button-1>", self._on_press)
        self.button.bind("<ButtonRelease-1>", self._on_release)
        # The Menubutton class posts a native menu on press and unposts it on
        # release. This control draws its own list. Those class bindings turn
        # one click into a second click.
        self.button.bindtags(tuple(
            tag for tag in self.button.bindtags() if tag != "Menubutton"
        ))

    def _width_for(self, values):
        longest = max((len(value) for value in values), default=0)
        return max(self._min_width, longest)

    def _sync_button(self, *_):
        try:
            text = self.variable.get()
            # A native Aqua menubutton with "" collapses; a space keeps the size.
            self.button.config(text=text if text else " ")
        except tk.TclError:
            pass

    def pack(self, **kwargs):
        self.button.pack(**kwargs)

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        try:
            self.button.config(state=tk.NORMAL if self._enabled else tk.DISABLED)
        except tk.TclError:
            pass
        if not self._enabled:
            self.close()

    def set_values(self, values):
        self.values = list(values)
        self.button.config(width=self._button_width)
        if not self.values:
            self.close()
            return
        if self.listbox is not None:
            self._fill()
            self._spot = None
            self.place()

    def _same_click(self, event):
        """True when this event is another copy of the click already handled.

        A copy can carry that click's serial or its timestamp. The next real
        click has a new serial and a later timestamp, so it is not held back.
        Nothing here waits before the next click is allowed.
        """
        serial = getattr(event, "serial", None)
        if serial not in (None, 0) and self._press_serial not in (None, 0):
            try:
                if int(serial) == int(self._press_serial):
                    return True
            except (TypeError, ValueError):
                pass
        stamp = getattr(event, "time", None)
        if stamp is None:
            return False
        try:
            stamp = int(stamp)
        except (TypeError, ValueError):
            return False
        for previous in (self._press_time, self._up_time):
            if previous is None:
                continue
            if abs(stamp - int(previous)) < 50:
                return True
        return False

    def _schedule_unseal(self):
        """Ignore the rest of this click, including a copy with a new timestamp.

        The copy is another window event from the click that opened the list.
        Those events are handled before the idle queue. The idle callback then
        accepts the next click. A person cannot click again before that, so
        this is not a delay. If the mouse-up has not been seen yet, one timer
        callback looks again. It does not run in the same idle flush, so the
        seal stays up while the button is still down. After that the next
        press is accepted even if the mouse-up was lost.
        """
        self._sealed = True
        self._seal_token += 1
        token = self._seal_token
        waited = {"n": 0}

        def unseal(menu=self, token=token, waited=waited):
            if menu._seal_token != token:
                return
            if menu._phase == "down" and waited["n"] < 1:
                waited["n"] += 1
                # A timer, not another idle. Idle callbacks chained from idle
                # run in the same breath and would drop the seal while the
                # mouse button is still down.
                try:
                    root.after(0, unseal)
                except (NameError, tk.TclError):
                    menu._sealed = False
                return
            menu._sealed = False

        try:
            root.after_idle(unseal)
        except (NameError, tk.TclError):
            self._sealed = False

    def _suppress_close(self, event):
        """The click that opened the list is not a click outside it."""
        if self._sealed or self._opening or self._phase == "down":
            return True
        return self._same_click(event)

    def _park_focus(self):
        try:
            if _settings_is_open():
                _focus_settings_card()
        except (NameError, tk.TclError):
            pass

    def _finish_press(self, event, park=True):
        """The mouse button is up. This click must not toggle anything else."""
        if self._phase != "down":
            return
        self._phase = "settled"
        stamp = getattr(event, "time", None)
        if stamp is not None:
            self._up_time = stamp
        # Focus moves after the press that is building the list, not during it.
        if park and not self._opening:
            self._park_focus()

    def _remember_press(self, event):
        self._phase = "down"
        self._press_time = getattr(event, "time", None)
        serial = getattr(event, "serial", None)
        self._press_serial = None if serial in (None, 0) else serial
        self._up_time = None
        self._row_chosen = False

    def _on_press(self, event):
        # Copies of the click that opened the list arrive with a new timestamp
        # once the list window exists. While this click is sealed they must
        # not close it. A press is still a new click when the mouse-up was
        # lost: ignoring every press while the phase says "down" ate the next
        # real click.
        if self._opening or self._sealed or self._same_click(event):
            return "break"
        self._remember_press(event)
        self._opening = True
        try:
            self.toggle()
        finally:
            self._opening = False
            self._schedule_unseal()
            if self._phase == "settled":
                self._park_focus()
        return "break"

    def _on_release(self, event):
        if self._opening:
            # The list is still being built from the press. Remember the
            # mouse-up and do not toggle a second time when the press returns.
            self._phase = "settled"
            stamp = getattr(event, "time", None)
            if stamp is not None:
                self._up_time = stamp
            return "break"
        if self._phase == "down":
            self._finish_press(event)
            return "break"
        if self._sealed or self._phase == "settled" or self._same_click(event):
            return "break"
        # macOS sometimes uses the first click only to move focus, and the
        # press never arrives. The release is the click in that case.
        self._phase = "settled"
        stamp = getattr(event, "time", None)
        self._press_time = stamp
        self._press_serial = None
        self._up_time = stamp
        self._row_chosen = False
        self._opening = True
        try:
            self.toggle()
        finally:
            self._opening = False
            self._schedule_unseal()
            self._park_focus()
        return "break"

    def toggle(self):
        if not self._enabled:
            return
        if self.panel is not None:
            self.close()
        else:
            self.open()

    def open(self):
        global _open_choice
        if not self.values:
            return
        if self.panel is not None:
            return
        if _open_choice is not None and _open_choice is not self:
            _open_choice.close()
        try:
            self._focus_before = root.focus_get()
        except tk.TclError:
            self._focus_before = None
        panel = tk.Toplevel(root)
        # Stay invisible until place() has the final screen position. Mapping
        # first paints the window at Tk's default spot, and macOS then slides
        # it into place.
        panel.withdraw()
        try:
            panel.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        panel.overrideredirect(True)
        # A help window does not become the key window, so closing it does not
        # stop the name and address fields from taking clicks.
        try:
            root.tk.call(
                "::tk::unsupported::MacWindowStyle", "style", panel,
                "help", "noActivates",
            )
        except tk.TclError:
            pass
        panel.withdraw()
        try:
            panel.attributes("-topmost", True)
        except tk.TclError:
            pass
        panel.configure(bg="#8a8a8a")
        height = min(max(len(self.values), 1), 16)
        listbox = tk.Listbox(
            panel,
            font=("Arial", 12),
            height=height,
            activestyle="none",
            exportselection=False,
            takefocus=0,
            borderwidth=0,
            highlightthickness=0,
            bg="#ffffff",
            fg="#000000",
            selectbackground=self._HOVER_BG,
            selectforeground=self._HOVER_FG,
            selectmode="browse",
            width=max(self._width_for(self.values), 12),
        )
        if len(self.values) > height:
            scroll = tk.Scrollbar(panel, orient="vertical", command=listbox.yview)
            listbox.config(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y", padx=(0, 1), pady=1)
        listbox.pack(side="left", fill="both", expand=True, padx=1, pady=1)
        self.panel = panel
        self.listbox = listbox
        self._cursor = self._selected_index()
        self._hover = None
        self._from_keys = False
        self._typed = ""
        self._fill()
        _open_choice = self
        self._spot = None
        self._reveal = True
        self.place()
        # place() maps the list. Scroll after that so the view is the one
        # the user actually sees, and the window itself does not move.
        self._scroll_selection_low()
        self._sync_hover_from_pointer()
        listbox.bind("<Enter>", self._on_motion)
        listbox.bind("<Motion>", self._on_motion)
        listbox.bind("<B1-Motion>", self._on_motion)
        listbox.bind("<Leave>", self._on_leave)
        listbox.bind("<Button-1>", self._on_row_press)
        listbox.bind("<ButtonRelease-1>", self._on_row_release)
        listbox.bind("<MouseWheel>", self._on_wheel)
        self._start_pointer()
        try:
            self.button.config(state="active")
        except tk.TclError:
            pass
        self._enable_keys()

    def _fill(self):
        self.listbox.delete(0, tk.END)
        for value in self.values:
            self.listbox.insert(tk.END, value)
        self._paint_rows()
        self._scroll_selection_low()

    def _scroll_selection_low(self):
        """Scroll up until the current choice is the last row still in view.

        If the choice is near the top, the list is already at its first row,
        so the choice stays where it is instead of being pushed to the bottom.
        """
        listbox = self.listbox
        index = self._selected_index()
        if listbox is None or index is None:
            return
        try:
            visible = int(float(listbox.cget("height")))
        except (tk.TclError, ValueError, TypeError):
            return
        visible = max(visible, 1)
        top = max(0, index - (visible - 1))
        try:
            listbox.yview(top)
        except tk.TclError:
            pass

    def _selected_index(self):
        try:
            return self.values.index(self.variable.get())
        except ValueError:
            return None

    def _paint_rows(self):
        listbox = self.listbox
        if listbox is None:
            return
        selected = self._selected_index()
        pointed = self._pointed_index()
        # Item colors are the current-value blue. The lighter hover blue is
        # also the listbox selection: on this Mac, changing an item's color
        # does not repaint until the selection moves.
        for index in range(len(self.values)):
            if index == selected:
                bg, fg = self._SELECTED_BG, self._SELECTED_FG
            elif index == pointed:
                bg, fg = self._HOVER_BG, self._HOVER_FG
            else:
                bg, fg = "#ffffff", "#000000"
            try:
                listbox.itemconfig(index, background=bg, foreground=fg)
            except tk.TclError:
                return
        try:
            listbox.selection_clear(0, tk.END)
            if pointed is not None and pointed != selected:
                listbox.activate(pointed)
                listbox.selection_set(pointed)
            elif selected is not None:
                listbox.activate(selected)
        except tk.TclError:
            return

    def _pointed_index(self):
        """Row to mark: the keyboard row after a key, otherwise the mouse row."""
        if self._from_keys:
            return self._cursor
        if self._hover is not None:
            return self._hover
        return self._cursor

    def _index_at(self, event):
        """Row under a listbox-relative event.

        The text box Aqua reports is shorter than the row slot, so a hit test
        that requires the pointer to sit inside that box drops clicks and
        never lights a hover. The row number comes from Tk's own @x,y index.
        Only the empty gap under the last row is rejected.
        """
        listbox = self.listbox
        if listbox is None:
            return None
        y = getattr(event, "y", None)
        if y is None:
            return None
        x = getattr(event, "x", None)
        if x is None:
            x = 4
        try:
            height = int(listbox.winfo_height())
            width = int(listbox.winfo_width())
        except tk.TclError:
            return None
        if height <= 1 or width <= 1:
            return None
        if y < 0 or y >= height or x < 0 or x >= width:
            return None
        try:
            index = int(listbox.index(f"@{int(x)},{int(y)}"))
        except (tk.TclError, ValueError, TypeError):
            return None
        if index < 0 or index >= len(self.values):
            return None
        try:
            box = listbox.bbox(index)
        except tk.TclError:
            return index
        if box and y >= box[1] + box[3] + 4:
            return None
        return index

    def _show_index(self, index):
        self._from_keys = True
        self._hover = None
        self._cursor = index
        try:
            self._pointer_xy = self.listbox.winfo_pointerxy()
        except (tk.TclError, AttributeError):
            self._pointer_xy = None
        self._paint_rows()
        if self.listbox is not None and index is not None:
            try:
                self.listbox.see(index)
            except tk.TclError:
                pass

    def _on_motion(self, event):
        index = self._index_at(event)
        try:
            self._pointer_xy = self.listbox.winfo_pointerxy()
        except (tk.TclError, AttributeError):
            pass
        if index == self._hover and not self._from_keys:
            return
        self._hover = index
        self._from_keys = False
        self._paint_rows()

    def _on_leave(self, _event):
        listbox = self.listbox
        if listbox is not None:
            try:
                px, py = listbox.winfo_pointerxy()
                lx, ly = listbox.winfo_rootx(), listbox.winfo_rooty()
                width, height = listbox.winfo_width(), listbox.winfo_height()
                if lx <= px < lx + width and ly <= py < ly + height:
                    return
            except tk.TclError:
                pass
        if self._hover is None:
            return
        self._hover = None
        self._paint_rows()

    def _on_row_press(self, event):
        """The row under the pointer is already highlighted. Pressing it chooses it."""
        # The click that opened the list can land on a row when the window
        # appears under the pointer. That is not a choice.
        if self._opening or self._sealed or self._same_click(event):
            return "break"
        index = self._index_at(event)
        if index is None:
            return "break"
        # This click's release often lands on the button after the list closes.
        # It belongs to this choice, so it must not open the list again.
        self._remember_press(event)
        self._row_chosen = True
        self._choose_index(index)
        self._schedule_unseal()
        return "break"

    def _start_pointer(self):
        """Follow the pointer while the list is open.

        A help window on this Mac does not get mouse-moved events, so the
        <Motion> binding never runs and no row lights up. The pointer
        position itself still updates.
        """
        self._stop_pointer()
        self._poll_pointer()

    def _stop_pointer(self):
        job = self._pointer_job
        self._pointer_job = None
        if job is None:
            return
        try:
            root.after_cancel(job)
        except (NameError, tk.TclError):
            pass

    def _poll_pointer(self):
        self._pointer_job = None
        if _open_choice is not self or self.listbox is None:
            return
        self._hover_from_screen_pointer()
        try:
            self._pointer_job = root.after(16, self._poll_pointer)
        except (NameError, tk.TclError):
            self._pointer_job = None

    def _hover_from_screen_pointer(self, force=False):
        listbox = self.listbox
        if listbox is None:
            return
        try:
            px, py = listbox.winfo_pointerxy()
            lx, ly = listbox.winfo_rootx(), listbox.winfo_rooty()
            width, height = listbox.winfo_width(), listbox.winfo_height()
        except tk.TclError:
            return
        xy = (px, py)
        inside = (
            width > 1 and height > 1
            and lx <= px < lx + width and ly <= py < ly + height
        )
        if (
            not force
            and self._from_keys
            and self._pointer_xy is not None
            and xy == self._pointer_xy
        ):
            return
        moved = self._pointer_xy is not None and xy != self._pointer_xy
        self._pointer_xy = xy
        if not inside:
            if self._hover is not None and (force or moved or not self._from_keys):
                self._hover = None
                if force or not self._from_keys:
                    self._paint_rows()
            return
        if self._from_keys and not moved and not force:
            return
        index = self._index_at(type("Ev", (), {"x": px - lx, "y": py - ly})())
        if index == self._hover and not self._from_keys:
            return
        self._hover = index
        self._from_keys = False
        self._paint_rows()

    def _sync_hover_from_pointer(self):
        """Mark the row under the pointer as soon as the list opens."""
        listbox = self.listbox
        if listbox is None:
            return
        try:
            listbox.update_idletasks()
            px, py = listbox.winfo_pointerxy()
            lx, ly = listbox.winfo_rootx(), listbox.winfo_rooty()
            width, height = listbox.winfo_width(), listbox.winfo_height()
        except tk.TclError:
            return
        if width <= 1 or height <= 1:
            return
        if not (lx <= px < lx + width and ly <= py < ly + height):
            return
        index = self._index_at(type("Ev", (), {"y": py - ly})())
        if index is None:
            return
        self._hover = index
        self._from_keys = False
        self._paint_rows()

    def _on_row_release(self, event):
        """Choose on the release only when the press never landed on a row.

        The release that belongs to the opening click, or to a row already
        chosen on the press, must not choose a second time.
        """
        if (
            self._row_chosen
            or self._opening
            or self._phase == "down"
            or self._same_click(event)
            or self.listbox is None
        ):
            self._row_chosen = False
            self._finish_press(event, park=False)
            return "break"
        index = self._index_at(event)
        if index is not None:
            self._choose_index(index)
        return "break"

    def _on_wheel(self, event):
        if self.listbox is None:
            return "break"
        step = -1 if event.delta > 0 else 1
        self.listbox.yview_scroll(step, "units")
        self._from_keys = False
        self._hover_from_screen_pointer(force=True)
        return "break"

    def _choose_index(self, index):
        if index is None or index < 0 or index >= len(self.values):
            self.close()
            return
        value = self.values[index]
        self.close()
        if self.variable.get() != value:
            self.variable.set(value)

    def _on_key(self, event):
        if _open_choice is not self or self.panel is None:
            return
        key = event.keysym
        if key == "Escape":
            self.close()
            return "break"
        if key in ("Return", "KP_Enter"):
            index = self._pointed_index()
            if index is None:
                index = self._selected_index()
            self._choose_index(index)
            return "break"
        if key == "Down":
            self._move(1)
            return "break"
        if key == "Up":
            self._move(-1)
            return "break"
        if key == "Home":
            if self.values:
                self._show_index(0)
            return "break"
        if key == "End":
            if self.values:
                self._show_index(len(self.values) - 1)
            return "break"
        if key == "BackSpace":
            self._typed = self._typed[:-1]
            self._typed_at = time.monotonic()
            if self._typed:
                self._jump_to(self._typed)
            return "break"
        # macOS Tk: Shift 0x1, Caps Lock 0x2, Control 0x4, Command 0x8,
        # Option 0x10. Command and Control keep their shortcuts. Everything
        # else, including Caps Lock, still jumps to a matching row.
        state = event.state or 0
        if state & (0x4 | 0x8):
            return
        char = event.char
        if (not char or not str(char).isprintable()) and len(key) == 1 and key.isprintable():
            char = key
        if not char or not str(char).isprintable():
            return
        self._type_char(char)
        return "break"

    def _move(self, delta):
        count = len(self.values)
        if count == 0:
            return
        current = self._pointed_index()
        if current is None:
            current = self._selected_index()
        base = -1 if current is None else current
        index = max(0, min(count - 1, base + delta))
        self._show_index(index)

    def _type_char(self, char):
        now = time.monotonic()
        if now - self._typed_at > self._TYPE_TIMEOUT:
            self._typed = ""
        self._typed_at = now
        trial = self._typed + char
        if self._jump_to(trial):
            self._typed = trial
            return
        if self._jump_to(char):
            self._typed = char
            return

    def _jump_to(self, prefix):
        folded = prefix.casefold()
        for index, value in enumerate(self.values):
            if value.casefold().startswith(folded):
                self._show_index(index)
                return True
        return False

    def _enable_keys(self):
        root.bind_class("ChoiceKeys", "<KeyPress>", self._on_key)

        def walk(widget):
            try:
                tags = widget.bindtags()
            except tk.TclError:
                return
            if "ChoiceKeys" not in tags:
                widget.bindtags(("ChoiceKeys",) + tuple(tags))
                self._keyed.append(widget)
            for child in widget.winfo_children():
                walk(child)

        walk(root)
        if self.panel is not None:
            walk(self.panel)

    def _disable_keys(self):
        for widget in self._keyed:
            try:
                widget.bindtags(tuple(tag for tag in widget.bindtags() if tag != "ChoiceKeys"))
            except tk.TclError:
                pass
        self._keyed = []
        try:
            root.unbind_class("ChoiceKeys", "<KeyPress>")
        except tk.TclError:
            pass

    def _focus_is_usable(self, widget, panel):
        if widget is None or widget is root:
            return False
        try:
            if not widget.winfo_exists():
                return False
        except tk.TclError:
            return False
        if panel is not None and (widget is panel or _widget_is_under(widget, panel)):
            return False
        return True

    def _restore_focus(self, panel):
        """Keep focus on a live field. Focusing the window itself makes the
        name and address boxes ignore clicks on macOS.

        While settings is up, focus stays off the main form. Forcing it back
        onto the name field lifts that field above the settings card.
        """
        try:
            if _settings_is_open():
                _raise_settings_drawings()
                _focus_settings_card()
                return
        except NameError:
            pass
        try:
            current = root.focus_get()
        except tk.TclError:
            current = None
        if self._focus_is_usable(current, panel):
            try:
                current.focus_force()
            except (tk.TclError, AttributeError):
                pass
            return
        target = self._focus_before
        if not self._focus_is_usable(target, panel):
            target = None
            try:
                target = name_entry
            except NameError:
                return
        try:
            target.focus_force()
        except (tk.TclError, AttributeError):
            pass

    def place(self):
        panel = self.panel
        if panel is None or self._placing:
            return
        self._placing = True
        try:
            try:
                hidden = not panel.winfo_viewable()
                x = self.button.winfo_rootx()
                y = self.button.winfo_rooty() + self.button.winfo_height()
                # Lay out while hidden. Idling a window that is already on
                # screen would paint the old position before the move.
                if hidden:
                    panel.update_idletasks()
                width = max(panel.winfo_reqwidth(), self.button.winfo_width(), 1)
                height = max(panel.winfo_reqheight(), 1)
            except tk.TclError:
                return
            screen_h = root.winfo_screenheight()
            if y + height > screen_h and self.button.winfo_rooty() > height:
                y = self.button.winfo_rooty() - height
            spot = (x, y, width, height)
            if self._spot == spot and not (hidden and self._reveal):
                return
            self._spot = spot
            try:
                panel.geometry(f"{width}x{height}+{x}+{y}")
                if hidden and self._reveal:
                    panel.deiconify()
                    # Mapping can put a help window back at the default spot.
                    # Apply the position again while it is still transparent.
                    panel.update_idletasks()
                    panel.geometry(f"{width}x{height}+{x}+{y}")
                    panel.update_idletasks()
                    try:
                        panel.attributes("-alpha", 1.0)
                    except tk.TclError:
                        pass
                panel.lift()
            except tk.TclError:
                pass
        finally:
            self._placing = False

    def close(self):
        global _open_choice
        self._stop_pointer()
        panel = self.panel
        self.panel = None
        self.listbox = None
        self._spot = None
        self._reveal = False
        self._hover = None
        self._cursor = None
        self._from_keys = False
        self._typed = ""
        self._row_chosen = False
        self._pointer_xy = None
        if _open_choice is self:
            _open_choice = None
        self._disable_keys()
        try:
            # Closing must not turn a disabled menu back on. Settings disables
            # the main form, and this button used to pop back to normal.
            self.button.config(state=tk.NORMAL if self._enabled else tk.DISABLED)
        except tk.TclError:
            pass
        self._restore_focus(panel)
        if panel is None:
            return
        try:
            panel.attributes("-topmost", False)
        except tk.TclError:
            pass
        try:
            panel.withdraw()
        except tk.TclError:
            pass

        def _destroy(panel=panel):
            try:
                if panel.winfo_exists():
                    panel.destroy()
            except tk.TclError:
                pass
            self._restore_focus(None)

        try:
            root.after(0, _destroy)
        except tk.TclError:
            _destroy()


# ───────────────────────────── GUI ─────────────────────────────
_disabled_tip = None
_disabled_tip_widgets = set()


def _tip_hide(_event=None):
    global _disabled_tip
    tip = _disabled_tip
    _disabled_tip = None
    if tip is None:
        return
    try:
        tip.destroy()
    except tk.TclError:
        pass


def _tip_target(widget):
    """A grayed download control under the pointer, or the note itself."""
    tip = _disabled_tip
    while widget is not None:
        if widget in _disabled_tip_widgets:
            return widget
        if tip is not None and widget == tip:
            return widget
        widget = getattr(widget, "master", None)
    return None


def _tip_show(event):
    """Keep the disabled-feature note on the pointer."""
    global _disabled_tip
    if not disableDownload:
        _tip_hide()
        return
    if _disabled_tip is None:
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        label = tk.Label(
            tip,
            text=_DISABLED_FEATURE_TIP,
            font=("Arial", 11),
            bg="#fff3c4",
            fg="#1a1a1a",
            justify="left",
            padx=8,
            pady=4,
            wraplength=280,
        )
        label.pack()
        _disabled_tip = tip
    try:
        _disabled_tip.geometry(f"+{event.x_root + 14}+{event.y_root + 18}")
        _disabled_tip.lift()
    except tk.TclError:
        _tip_hide()


def _tip_follow(event):
    """Show the note only while the pointer is on a download control disableDownload locked."""
    if not disableDownload:
        return
    try:
        under = root.winfo_containing(event.x_root, event.y_root)
    except (NameError, tk.TclError):
        _tip_hide()
        return
    if _tip_target(under) is None:
        _tip_hide()
        return
    _tip_show(event)


def _bind_disabled_tip(widget):
    _disabled_tip_widgets.add(widget)
    widget.bind("<Enter>", _tip_show, add="+")
    widget.bind("<Motion>", _tip_show, add="+")
    widget.bind("<Leave>", _tip_follow, add="+")


_GEAR_SIZE = 30
_GEAR_CORNER = 8
# A flat dark sheet drawn inside this window. The gear and the gold are placed
# above it. No screen capture, so macOS is not asked for the camera or mic.
_LAYER_ALPHA = 0.75
_settings_open = False
_underlay_states = None
# Dot and text boxes inside gold_row: x, y, w, h, x, y, w, h.
_gold_layout = None
# Screen box of the gold ink, so a click on the words does not close settings.
_gold_hit = None


def _gear_points(cx, cy, teeth, outer, root):
    """Flat-tipped teeth around a hub. The shape is symmetric about the center."""
    import math
    points = []
    for i in range(teeth):
        mid = -math.pi / 2 + (2 * math.pi * i) / teeth
        pitch = math.pi / teeth
        bite = pitch * 0.56
        for ang, radius in (
            (mid - pitch, root),
            (mid - bite, outer),
            (mid + bite, outer),
            (mid + pitch, root),
        ):
            points.extend((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    return points


def _gear_palette(canvas):
    """Dark gear on a light window, light gear on a dark window."""
    sample = canvas.master if canvas.master is not None else canvas
    try:
        if "transparent" in str(sample.cget("bg")).lower():
            sample = root
        red, green, blue = sample.winfo_rgb(sample.cget("bg"))
    except (NameError, tk.TclError):
        red = green = blue = 50000
    luma = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 65535
    if luma > 0.45:
        return "#f4f4f4", "#2a2a2a", "#6a6a6a"
    return "#3a3a3a", "#f2f2f2", "#a0a0a0"


def _draw_settings_gear(canvas):
    """Paint a gear in the middle of its square button."""
    face, ink, edge = _gear_palette(canvas)
    canvas.delete("all")
    canvas.configure(bg=face)
    size = int(canvas.cget("width"))
    canvas.create_rectangle(
        1, 1, size - 2, size - 2,
        outline=edge, width=1, fill=face, tags="face",
    )
    cx = (size - 1) / 2
    cy = (size - 1) / 2
    outer = size * 0.36
    root_r = outer * 0.68
    hole = outer * 0.30
    canvas.create_polygon(
        _gear_points(cx, cy, 8, outer, root_r),
        fill=ink, outline=ink, tags="gear",
    )
    canvas.create_oval(
        cx - hole, cy - hole, cx + hole, cy + hole,
        fill=face, outline=face, tags="gear",
    )


def _raise_window(widget):
    """Put the widget above its siblings.

    A canvas's own lift() raises a drawn shape, not the canvas window, so the
    gear would stay buried under the dim layer.
    """
    tk.Misc.tkraise(widget)


def _position_gear():
    """Keep the gear button in the top-right corner, with equal top and right gaps."""
    try:
        gear_button.place(
            relx=1.0,
            x=-_GEAR_CORNER,
            y=_GEAR_CORNER,
            anchor="ne",
            width=_GEAR_SIZE,
            height=_GEAR_SIZE,
        )
        gear_button.configure(cursor="pointinghand")
        if _settings_open:
            _raise_settings_drawings()
        else:
            _raise_window(gear_button)
        height = header_bar.winfo_height()
        if height <= 1:
            return
        bottom = max(_GEAR_SIZE - height, 0)
        raw = header_bar.pack_info().get("pady", (0, 0))
        if isinstance(raw, str):
            parts = raw.split()
            current = int(float(parts[-1])) if parts else 0
        elif isinstance(raw, (tuple, list)):
            current = int(raw[-1]) if raw else 0
        else:
            current = int(raw)
        if current != bottom:
            header_bar.pack_configure(pady=(_GEAR_CORNER, bottom))
    except (NameError, tk.TclError, ValueError):
        pass


def _hex_color(widget):
    try:
        red, green, blue = widget.winfo_rgb(widget.cget("bg"))
    except tk.TclError:
        return "#323232"
    return "#{:02x}{:02x}{:02x}".format(
        red * 255 // 65535,
        green * 255 // 65535,
        blue * 255 // 65535,
    )


def _panel_border_color(widget):
    try:
        red, green, blue = widget.winfo_rgb(widget.cget("bg"))
    except tk.TclError:
        return "#3a3a3a"
    luma = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 65535
    if luma > 0.45:
        return "#2c2c2c"
    return "#f2f2f2"


def _settings_is_open():
    return bool(_settings_open)


def _main_underlay_widgets():
    widgets = []
    for name in (
        "name_entry", "address_entry", "search_button", "links_button",
        "clean_view_box",
    ):
        try:
            widgets.append(globals()[name])
        except (KeyError, NameError):
            pass
    return widgets


def _set_underlay_blocked(blocked):
    """Disable the main form while settings is up, then put the old states back."""
    global _underlay_states
    if blocked:
        if _underlay_states is not None:
            return
        saved = []
        for widget in _main_underlay_widgets():
            try:
                saved.append((widget, "state", widget.cget("state")))
                widget.config(state=tk.DISABLED)
            except tk.TclError:
                pass
        for name in ("state_dropdown", "county_dropdown"):
            try:
                menu = globals()[name]
            except (KeyError, NameError):
                continue
            saved.append((menu, "menu", bool(getattr(menu, "_enabled", True))))
            try:
                menu.set_enabled(False)
            except tk.TclError:
                pass
        _underlay_states = saved
        return
    saved = _underlay_states
    _underlay_states = None
    for item, kind, state in saved or []:
        try:
            if kind == "menu":
                item.set_enabled(state)
            else:
                item.config(state=state)
        except tk.TclError:
            pass


def _enforce_underlay_block():
    """Keep the main form disabled if a refresh turned it back on."""
    if not _settings_open:
        return
    for widget in _main_underlay_widgets():
        try:
            if str(widget.cget("state")) != tk.DISABLED:
                widget.config(state=tk.DISABLED)
        except tk.TclError:
            pass
    for name in ("state_dropdown", "county_dropdown"):
        try:
            menu = globals()[name]
            if getattr(menu, "_enabled", True):
                menu.set_enabled(False)
        except (KeyError, NameError, tk.TclError):
            pass


def _open_choice_panel():
    try:
        choice = _open_choice
    except NameError:
        return None
    if choice is None:
        return None
    return getattr(choice, "panel", None)


def _hide_settings_drawings():
    """Take the dim, the gold copies, and the card off the page."""
    for name in ("settings_scrim", "settings_gold_dot", "settings_gold_text", "settings_border"):
        try:
            globals()[name].place_forget()
        except (KeyError, NameError, tk.TclError):
            pass


def _raise_settings_drawings():
    """Dim at the back, then the gold, the card, and the gear on top of this window."""
    try:
        tk.Misc.tkraise(settings_scrim)
        tk.Misc.tkraise(settings_gold_dot)
        tk.Misc.tkraise(settings_gold_text)
        tk.Misc.tkraise(settings_border)
        tk.Misc.tkraise(gear_button)
    except (NameError, tk.TclError):
        pass


def _sheet_match_color():
    """Dark sheet color, the header with 75% black on it."""
    try:
        red, green, blue = header_bar.winfo_rgb(header_bar.cget("bg"))
    except (NameError, tk.TclError):
        red = green = blue = 50 * 65535 // 255

    def channel(value):
        return (value * 255 // 65535) // 4

    return "#{:02x}{:02x}{:02x}".format(channel(red), channel(green), channel(blue))


def _place_gold_copies():
    """Draw the bullet and the words again, above the dim, in the header's place."""
    layout = _gold_layout
    if not layout:
        try:
            settings_gold_dot.place_forget()
            settings_gold_text.place_forget()
        except (NameError, tk.TclError):
            pass
        return
    try:
        row_x = gold_row.winfo_rootx() - root.winfo_rootx()
        row_y = gold_row.winfo_rooty() - root.winfo_rooty()
        text = str(gold_label.cget("text") or "")
        color = str(gold_dot.cget("fg"))
        wrap = int(float(gold_label.cget("wraplength")))
    except (NameError, tk.TclError, ValueError):
        return
    dot_x, dot_y, dot_w, dot_h, text_x, text_y, text_w, text_h = layout
    ink = _sheet_match_color()
    try:
        settings_gold_dot.configure(bg=ink, fg=color)
        settings_gold_dot.place(
            x=row_x + dot_x, y=row_y + dot_y, width=max(dot_w, 1), height=max(dot_h, 1),
        )
        if text and text_w > 0 and text_h > 0:
            pad_x = _label_pad(gold_label, "padx") + _label_pad(gold_label, "bd")
            settings_gold_text.configure(
                bg=ink, fg="#ffffff", text=text,
                wraplength=wrap if wrap > 0 else 0, padx=pad_x,
            )
            settings_gold_text.place(
                x=row_x + text_x, y=row_y + text_y,
                width=max(text_w, 1) + (2 * pad_x), height=max(text_h, 1),
            )
        else:
            settings_gold_text.place_forget()
    except (NameError, tk.TclError):
        pass


def _layout_settings_drawings():
    """Put the dim, the gold, the card, and the gear back in their places."""
    try:
        settings_scrim.configure(bg=_sheet_match_color())
        settings_scrim.place(x=0, y=0, relwidth=1, relheight=1)
        _place_gold_copies()
        inset, top, card_w, card_h = _card_box()
        settings_border.place(x=inset, y=top, width=card_w, height=card_h)
        _position_gear()
        _raise_settings_drawings()
    except (NameError, tk.TclError):
        pass


def _sync_gold_overlay_color():
    """Keep the copied bullet on the same blink as the real one."""
    if not _settings_open:
        return
    try:
        settings_gold_dot.configure(fg=str(gold_dot.cget("fg")))
    except (NameError, tk.TclError):
        pass


def close_settings():
    """Remove the dim and the card, and turn the main form back on."""
    global _settings_open
    if getattr(_place_settings, "busy", False):
        return
    was_open = _settings_open
    _settings_open = False
    _tip_hide()
    try:
        if _open_choice is not None:
            _open_choice.close()
    except (NameError, tk.TclError):
        pass
    _hide_settings_drawings()
    if was_open:
        _set_underlay_blocked(False)
        try:
            _position_gear()
        except (NameError, tk.TclError):
            pass
        try:
            align_gold_text()
        except (NameError, tk.TclError):
            pass
        try:
            _keep_focus_off_root()
        except (NameError, tk.TclError):
            pass


def _widget_is_choice_button(widget):
    """True when the click is on a dropdown face, not the page around it."""
    while widget is not None:
        try:
            if widget.winfo_class() == "Menubutton":
                return True
        except tk.TclError:
            return False
        widget = getattr(widget, "master", None)
    return False


def _focus_settings_card():
    """Hold focus on a text field inside the card.

    A menubutton on this Mac ignores the click that merely moves focus off the
    main window or off a plain frame. The main search menus do not do that,
    because focus is already sitting on the name field. The settings card has
    no visible field, so this hidden one plays that role. Focusing the card
    frame, or the main window, is what made the next dropdown click do nothing.
    """
    if not _settings_open:
        return
    try:
        current = root.focus_get()
    except (NameError, tk.TclError):
        current = None
    try:
        if (
            current is not None
            and current is not root
            and current is not settings
            and current.winfo_exists()
            and _widget_is_under(current, settings)
        ):
            return
        settings_focus.focus_force()
    except (NameError, tk.TclError):
        pass


def _place_settings():
    """Cover the page with the dark sheet and put the card on top of it."""
    if not _settings_open or getattr(_place_settings, "busy", False):
        return
    _place_settings.busy = True
    try:
        try:
            if not root.winfo_viewable():
                return
        except tk.TclError:
            return
        first = True
        try:
            first = not settings_scrim.winfo_ismapped()
        except (NameError, tk.TclError):
            return
        if first:
            align_gold_text.keep_visible = True
            try:
                align_gold_text()
            except (NameError, tk.TclError):
                pass
            finally:
                align_gold_text.keep_visible = False
        _layout_settings_drawings()
        if first:
            try:
                gold_dot.place_forget()
                gold_label.place_forget()
            except (NameError, tk.TclError):
                pass
            _focus_settings_card()
            # Paint while the gear is still held, so a long press is not slower.
            try:
                root.update()
            except tk.TclError:
                pass
    finally:
        _place_settings.busy = False


def _track_settings_layers():
    """Move the card and the gold with the window."""
    if not _settings_open or getattr(_place_settings, "busy", False):
        return
    try:
        if not settings_scrim.winfo_ismapped():
            return
    except (NameError, tk.TclError):
        return
    _layout_settings_drawings()


def toggle_settings(_event=None):
    global _settings_open
    if getattr(_place_settings, "busy", False):
        return "break"
    if _settings_is_open():
        close_settings()
        return "break"
    try:
        if _open_choice is not None:
            _open_choice.close()
    except (NameError, tk.TclError):
        pass
    _settings_open = True
    # The card has to be up before the form is disabled, and focus must not
    # sit on the main window or the first dropdown click is thrown away.
    _place_settings()
    _focus_settings_card()
    if _settings_open and _underlay_states is None:
        _set_underlay_blocked(True)
    return "break"


def _gear_box(window_width):
    """Pixel box of the gear button inside the main window."""
    return (
        max(int(window_width) - _GEAR_CORNER - _GEAR_SIZE, 0),
        _GEAR_CORNER,
        _GEAR_SIZE,
        _GEAR_SIZE,
    )


def _card_box():
    """Same card rectangle the settings panel has always used, in page coordinates."""
    inset = max(int(round(root.winfo_fpixels("0.5i"))), 24)
    gear_bottom = _GEAR_CORNER + _GEAR_SIZE + 8
    try:
        header_bottom = (
            header_bar.winfo_rooty() - root.winfo_rooty() + header_bar.winfo_height()
        )
    except (NameError, tk.TclError):
        header_bottom = inset
    top = max(inset, gear_bottom, header_bottom)
    width = max(root.winfo_width() - (2 * inset), 280)
    height = max(root.winfo_height() - inset - top, 220)
    return inset, top, width, height


def _label_pad(widget, option):
    """First value of a Tk padding option. It may be one number or a pair."""
    try:
        parts = str(widget.cget(option)).split()
        return int(float(parts[0])) if parts else 0
    except (tk.TclError, ValueError, TypeError):
        return 0


def _on_scrim_click(event=None):
    """A click on the dimmed page, including the gold, closes settings."""
    if getattr(_place_settings, "busy", False):
        return "break"
    close_settings()
    return "break"

def _on_settings_close_click(_event=None):
    close_settings()
    return "break"


def _settings_click_keeps_open(widget, event=None):
    """Clicks on the gear, the card, or an open dropdown stay open.

    The gold status is part of the dimmed page. A click there closes settings.
    """
    if widget is None:
        return False
    try:
        if (
            widget is gear_button
            or _widget_is_under(widget, gear_button)
        ):
            return True
        if widget is settings_border or _widget_is_under(widget, settings_border):
            return True
    except (NameError, tk.TclError):
        return False
    try:
        if _click_is_in_open_choice(widget):
            return True
    except (NameError, tk.TclError):
        pass
    return False


def _close_settings_on_outside_click(event):
    if not _settings_is_open():
        return
    if getattr(_place_settings, "busy", False):
        return
    widget = getattr(event, "widget", None)
    if _settings_click_keeps_open(widget, event):
        # Focus is parked on the release, not here. Moving it during this
        # press is what made the dropdown ignore the click.
        try:
            inside = widget is settings_border or _widget_is_under(widget, settings_border)
        except (NameError, tk.TclError):
            inside = False
        # The dropdown toggles itself. Closing it here and then letting the
        # button toggle again makes one click do nothing, or close at once.
        if _widget_is_choice_button(widget):
            return
        if inside and _open_choice is not None and not _click_is_in_open_choice(widget):
            try:
                # The click that opened the list can be delivered again to the
                # card. Closing on that copy is the menu vanishing at once.
                if _open_choice._suppress_close(event):
                    return
                _open_choice.close()
            except (NameError, tk.TclError, AttributeError):
                pass
        return
    close_settings()
    return "break"


def _arm_settings_click_watch():
    """See every click in this window, including ones a widget swallows."""
    root.bind_class("SettingsWatch", "<Button-1>", _close_settings_on_outside_click)

    def walk(widget):
        try:
            tags = widget.bindtags()
        except tk.TclError:
            return
        if "SettingsWatch" not in tags:
            widget.bindtags(("SettingsWatch",) + tuple(tags))
        for child in widget.winfo_children():
            walk(child)

    walk(root)


def _on_manual_state_change(*_):
    state = manual_state_var.get()
    counties = configured_counties(state)
    try:
        manual_county_dropdown.set_values(counties)
    except (NameError, tk.TclError):
        return
    if not counties:
        return
    if manual_county_var.get() not in counties:
        manual_county_var.set(counties[0])


def _on_manual_update_click():
    if disableDownload:
        return
    try:
        request_manual_update(manual_state_var.get(), manual_county_var.get())
    except (NameError, tk.TclError):
        return


def build_gui():
    global root, state_var, state_dropdown, county_var, county_dropdown
    global name_entry, address_entry, search_button, loading_dot, loading_label
    global output, links_button, gold_dot, gold_label, gold_row, update_prompt, county_update_line
    global position_loading, auto_update_var, clean_view_var, map_link_type_var, map_link_dropdown
    global auto_update_box, auto_update_label, clean_view_box, clean_view_label
    global file_mode_tab, live_mode_tab, mode_tab_frame
    global settings, settings_border, settings_close, settings_focus, header_bar, gear_button
    global settings_scrim, settings_gold_dot, settings_gold_text
    global manual_state_var, manual_county_var, manual_state_dropdown, manual_county_dropdown
    global manual_update_button, manual_state_label, manual_county_label

    root = tk.Tk()
    _configure_macos_app(root)
    root.title("County Property Lookup")
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{int(sw * 0.5)}x{sh - 100}+0+0")

    header_bar = tk.Frame(root)
    header_bar.pack(
        fill="x",
        padx=(10, _GEAR_CORNER + _GEAR_SIZE + 8),
        pady=(_GEAR_CORNER, 0),
    )
    gear_button = tk.Canvas(
        root,
        width=_GEAR_SIZE,
        height=_GEAR_SIZE,
        highlightthickness=0,
        bd=0,
        bg="#3a3a3a",
        cursor="pointinghand",
        takefocus=0,
    )
    _draw_settings_gear(gear_button)
    gear_button.bind("<Button-1>", toggle_settings)
    _position_gear()

    card_bg = _hex_color(root)
    border_bg = _panel_border_color(root)

    # A plain dark sheet on this window. Nothing here records the screen.
    settings_scrim = tk.Frame(
        root, bg="#0c0c0c", bd=0, highlightthickness=0, takefocus=0, cursor="arrow",
    )
    settings_scrim.bind("<Button-1>", _on_scrim_click)
    settings_gold_dot = tk.Label(
        root, text="●", font=("Arial", 18), fg="#6e5600",
        bg="#0c0c0c", padx=0, pady=0, bd=0, highlightthickness=0, takefocus=0,
    )
    settings_gold_text = tk.Label(
        root, text="", font=("Arial", 10), fg="#ffffff",
        bg="#0c0c0c", justify="left", anchor="w",
        padx=0, pady=0, bd=0, highlightthickness=0, takefocus=0,
    )
    settings_border = tk.Frame(root, bg=border_bg, bd=0, highlightthickness=0)
    settings = tk.Frame(settings_border, bg=card_bg, bd=0, highlightthickness=0)
    # Holds keyboard focus while settings is open. It is not a visible field.
    # See _focus_settings_card for why a frame cannot do this job.
    settings_focus = tk.Entry(
        settings,
        width=1,
        bd=0,
        relief="flat",
        highlightthickness=0,
        insertwidth=0,
        bg=card_bg,
        takefocus=0,
        exportselection=False,
    )
    settings_focus.place(x=0, y=0, width=1, height=1)
    settings_focus.lower()
    settings.pack(fill="both", expand=True, padx=3, pady=3)
    settings_close = tk.Label(
        settings,
        text="\u00d7",
        font=("Arial", 20),
        cursor="pointinghand",
        padx=4,
        pady=0,
        takefocus=0,
        bg=card_bg,
    )
    settings_close.pack(anchor="nw", padx=(6, 0), pady=(2, 0))
    settings_close.bind("<Button-1>", _on_settings_close_click)

    mode_tab_frame = tk.Frame(settings)
    mode_tab_frame.pack(fill="x", padx=16, pady=(8, 0), anchor="w")
    file_mode_tab = tk.Label(
        mode_tab_frame,
        text=SEARCH_MODE_FILE_LABEL,
        font=("Arial", 12),
        padx=12,
        pady=6,
        cursor="pointinghand",
        takefocus=0,
        bd=0,
        highlightthickness=0,
    )
    file_mode_tab.pack(side="left")

    def _on_file_mode_tab(_e):
        if disableDownload:
            return "break"
        select_search_mode(SEARCH_MODE_FILE)

    file_mode_tab.bind("<Button-1>", _on_file_mode_tab)
    live_mode_tab = tk.Label(
        mode_tab_frame,
        text=SEARCH_MODE_LIVE_LABEL,
        font=("Arial", 12),
        padx=12,
        pady=6,
        cursor="pointinghand",
        takefocus=0,
        bd=0,
        highlightthickness=0,
    )
    live_mode_tab.pack(side="left", padx=(6, 0))
    live_mode_tab.bind("<Button-1>", lambda _e: select_search_mode(SEARCH_MODE_LIVE))
    _paint_mode_tabs()
    _bind_disabled_tip(file_mode_tab)

    saved_auto_update = False if disableDownload else _read_auto_update_pref()
    if saved_auto_update:
        _auto_update_on.set()
    else:
        _auto_update_on.clear()
    auto_update_var = tk.BooleanVar(value=saved_auto_update)
    # Box and sentence are separate so the box can sit 2px lower on the text.
    # The row is only as wide as the box plus the words, so clicks past the
    # sentence do not toggle it.
    auto_update_row, auto_update_box, auto_update_label = _pack_labeled_checkbutton(
        settings,
        "Allow database auto update?",
        auto_update_var,
        on_auto_update_toggle,
        anchor="w",
        padx=16,
        pady=(14, 0),
    )
    if disableDownload:
        auto_update_box.config(state=tk.DISABLED)
        auto_update_label.config(fg=_AUTO_UPDATE_DISABLED_FG)
    _bind_disabled_tip(auto_update_row)
    _bind_disabled_tip(auto_update_box)
    _bind_disabled_tip(auto_update_label)

    manual_row = tk.Frame(settings)
    manual_row.pack(anchor="w", padx=16, pady=(16, 0))
    manual_update_button = tk.Button(
        manual_row,
        text="Manually Update County",
        font=("Arial", 12),
        command=_on_manual_update_click,
        takefocus=0,
    )
    manual_update_button.pack(side="left", anchor="n")
    manual_state_label = tk.Label(manual_row, text="State:", font=("Arial", 12))
    manual_state_label.pack(side="left", padx=(14, 5), anchor="n")
    manual_state_var = tk.StringVar(value="Oregon")
    manual_state_dropdown = ChoiceMenu(
        manual_row, manual_state_var, list(CONFIG.keys()), 15,
    )
    manual_state_dropdown.pack(
        side="left", padx=(0, 14), pady=(_DROPDOWN_Y_NUDGE, 0), anchor="n",
    )
    manual_county_label = tk.Label(manual_row, text="County:", font=("Arial", 12))
    manual_county_label.pack(side="left", padx=(0, 5), anchor="n")
    manual_county_var = tk.StringVar(value=configured_counties("Oregon")[0])
    manual_county_dropdown = ChoiceMenu(
        manual_row, manual_county_var, configured_counties("Oregon"), 25,
    )
    manual_county_dropdown.pack(
        side="left", pady=(_DROPDOWN_Y_NUDGE, 0), anchor="n",
    )
    manual_state_var.trace_add("write", _on_manual_state_change)
    _bind_disabled_tip(manual_row)
    _bind_disabled_tip(manual_update_button)
    _bind_disabled_tip(manual_state_label)
    _bind_disabled_tip(manual_county_label)
    _bind_disabled_tip(manual_state_dropdown.button)
    _bind_disabled_tip(manual_county_dropdown.button)
    root.bind_all("<Motion>", _tip_follow, add="+")

    map_row = tk.Frame(settings)
    map_row.pack(anchor="w", padx=16, pady=(16, 0))
    tk.Label(map_row, text="Map Link Type:", font=("Arial", 12)).pack(
        side="left", padx=(0, 5), anchor="n",
    )
    map_link_type_var = tk.StringVar(value=MAP_LINK_GOOGLE_MAPS)
    map_link_dropdown = ChoiceMenu(
        map_row, map_link_type_var, list(MAP_LINK_TYPES), 12,
    )
    map_link_dropdown.pack(
        side="left", pady=(_DROPDOWN_Y_NUDGE, 0), anchor="n",
    )

    gold_row = tk.Frame(header_bar)
    gold_row.pack(side="left", anchor="w", fill="x", expand=True)
    # padx/bd stay 0 so the bullet lines up with the auto-update checkbox.
    # place() at a small negative x pulls the glyph 1–2px left of the checkbox.
    gold_dot = tk.Label(
        gold_row, text="●", font=("Arial", 18), fg="#6e5600",
        padx=0, pady=0, bd=0, highlightthickness=0,
    )
    gold_row.pack_propagate(False)
    gold_row.configure(height=gold_dot.winfo_reqheight())
    gold_dot.place(x=_GOLD_DOT_X, y=0)
    gold_label = tk.Label(
        gold_row, text="", font=("Arial", 10), fg="#ffffff",
        justify="left", anchor="w",
    )
    status_frame = tk.Frame(root)
    status_frame.pack(fill="x", padx=10, pady=(2, 0), anchor="w")
    update_prompt = tk.Label(
        status_frame, text="", font=("Arial", 10), fg="#ffffff",
        justify="left", anchor="w",
    )
    # height=1 keeps this row the same size while the words are hidden, so the
    # controls under it do not jump when a county finishes.
    county_update_line = tk.Label(
        status_frame, text="", font=("Arial", 10), fg="#ffffff",
        justify="left", anchor="w", height=1,
    )
    county_update_line.pack(anchor="w", fill="x")

    dropdown_frame = tk.Frame(root)
    dropdown_frame.pack(pady=(10, 2))

    tk.Label(dropdown_frame, text="State:", font=("Arial", 12)).pack(
        side="left", padx=(0, 5), anchor="n",
    )
    state_var = tk.StringVar(value="Oregon")
    state_dropdown = ChoiceMenu(
        dropdown_frame, state_var, list(CONFIG.keys()) + [COUNTRYWIDE], 15,
    )
    state_dropdown.pack(side="left", padx=(0, 20), pady=(_DROPDOWN_Y_NUDGE, 0), anchor="n")

    tk.Label(dropdown_frame, text="County:", font=("Arial", 12)).pack(
        side="left", padx=(0, 5), anchor="n",
    )
    county_var = tk.StringVar(value=configured_counties("Oregon")[0])
    county_dropdown = ChoiceMenu(
        dropdown_frame, county_var, configured_counties("Oregon") + ["Statewide"], 25,
    )
    county_dropdown.pack(side="left", pady=(_DROPDOWN_Y_NUDGE, 0), anchor="n")

    tk.Label(root, text="Enter Name:", font=("Arial", 12)).pack(pady=(10, 2))
    name_entry = tk.Entry(root, font=("Arial", 14), width=45)
    name_entry.pack(pady=2)
    name_entry.bind("<Button-1>", _focus_entry, add="+")
    name_entry.bind("<KeyRelease>", on_key_release)

    tk.Label(root, text="Enter Address (partial OK):", font=("Arial", 12)).pack(pady=(10, 2))
    address_entry = tk.Entry(root, font=("Arial", 14), width=45)
    address_entry.pack(pady=2)
    address_entry.bind("<Button-1>", _focus_entry, add="+")
    address_entry.bind("<KeyRelease>", on_key_release)

    root.bind("<Return>", lambda e: trigger_action())
    root.bind("<KP_Enter>", lambda e: trigger_action())

    control_frame = tk.Frame(root, height=55)
    control_frame.pack(fill="x", pady=10)
    control_frame.pack_propagate(False)

    search_button = tk.Button(control_frame, text="Search", font=("Arial", 12), command=search_name, width=28)
    search_button.place(relx=0.5, rely=0.5, anchor="center")
    search_button.config(state=tk.DISABLED)
    global searches_allowed
    searches_allowed = False

    loading_dot = tk.Label(control_frame, text="●", font=("Arial", 18), fg="#cc0000")
    loading_label = tk.Label(control_frame, text="", font=("Arial", 10), fg="#ffffff")

    def position_loading():
        root.update_idletasks()
        try:
            bx, by = search_button.winfo_x(), search_button.winfo_y()
            bw, bh = search_button.winfo_width(), search_button.winfo_height()
            dy = by + bh // 2
            dx = bx + bw + 12
            # The 18pt bullet's ink sits below the middle of its line box.
            # dy-2 keeps the bullet on the button; +1 lowers the 10pt label onto that ink.
            loading_dot.place(x=dx, y=dy - 2, anchor="w")
            loading_label.place(x=dx + loading_dot.winfo_width() + 4, y=dy + 1, anchor="w")
        except Exception:
            pass

    global _shown_state, _shown_county
    _shown_state = state_var.get()
    _shown_county = county_var.get()
    state_var.trace_add("write", update_county_dropdown)
    county_var.trace_add("write", on_county_change)

    root.after(0, lambda: (state_var.set("Oregon"), county_var.set(configured_counties("Oregon")[0])))
    root.after(50, position_loading)
    root.after(50, fit_status_wrap)
    root.bind("<Configure>", fit_status_wrap, add="+")
    root.bind("<FocusIn>", on_app_focus_change, add="+")
    root.bind("<FocusOut>", on_app_focus_change, add="+")

    search_button.bind("<Configure>", lambda e: position_loading())

    links_button_frame = tk.Frame(root)
    links_button_frame.pack(fill="x", padx=10, pady=(5, 0))
    links_button = tk.Button(
        links_button_frame,
        text="Display County Search Links",
        font=("Arial", 11),
        command=show_county_search_links,
    )

    results_opt_frame = tk.Frame(links_button_frame)
    # Pack the right-hand controls first so "Clean View" keeps its full width.
    results_opt_frame.pack(side="right", padx=(8, 0))
    links_button.pack(side="left")

    clean_view_var = tk.BooleanVar(value=False)
    _, clean_view_box, clean_view_label = _pack_labeled_checkbutton(
        results_opt_frame,
        "Clean View",
        clean_view_var,
        on_clean_view_toggle,
        side="left",
        pady=(_DROPDOWN_Y_NUDGE + 1, 0),
        anchor="n",
    )

    output = scrolledtext.ScrolledText(
        root, font=("Arial", 10), height=30, cursor="arrow",
        state=tk.NORMAL, takefocus=0, highlightthickness=0,
        insertwidth=0, undo=False, autoseparators=False,
    )
    output.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
    output.bind("<Button-1>", _on_output_click)
    _bind_results_scroll()

    root.bind("<Button-1>", clear_entry_selections, add="+")
    _arm_settings_click_watch()
    _sync_search_controls()
    root.after(100, begin_data_services)

