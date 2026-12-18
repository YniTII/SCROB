"""
RoboArm Control Studio — управление 6-осевым роботом-манипулятором (Arduino).

Режимы работы:
  • РУЧНОЙ  — оси двигаются сразу при нажатии кнопок +/−; отдельная
              регулировка скорости ручного режима.
  • АВТО    — запуск программы (последовательности точек) с паузами,
              отдельной скоростью и опцией зацикливания.

Формат данных: robot_program.json (версия 2)
  {
    "version": 2,
    "settings": {"manual_speed": 50, "auto_speed": 30, "loop": true},
    "points": [
      {"id": 1, "name": "Дом", "angles": [90,90,90,90,90],
       "gripper": "open", "pause": 1.0, "enabled": true}
    ]
  }
Старый формат robot_positions.json импортируется автоматически.

Протокол Arduino (текстовые команды, '\\n' в конце):
  A,<скорость 0-100>   — скорость движения сервоприводов
  M,<ось 1-5>,<угол>   — движение отдельной оси
  P,<a1..a5>,<g>       — все углы одной командой (g = 180 открыт / 0 закрыт)
  G,<180|0>            — захват открыть/закрыть
  STOP                 — остановка выполнения
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import serial
import serial.tools.list_ports
import json
import os
import shutil
from datetime import datetime

# ---------------- КОНСТАНТЫ ----------------

NUM_AXES = 5                       # оси 1-5
GRIPPER_INDEX = 5                  # 6-я ось — захват
BAUDRATE = 9600

PROGRAM_FILE = "robot_program.json"
LEGACY_FILE = "robot_positions.json"
BACKUP_FILE = "robot_program.backup.json"

MIN_ANGLE, MAX_ANGLE = 0, 180
STEP = 5

GRIPPER_OPEN_ANGLE = 180
GRIPPER_CLOSE_ANGLE = 0

ACCENT = "#4f6df5"
OK_COLOR = "#1a9e4b"
ERR_COLOR = "#d64545"
MUTED = "#8a93a6"
BG = "#eef1f7"
CARD = "#ffffff"
BORDER = "#dfe4ee"

AXIS_NAMES = ["База", "Плечо", "Локоть", "Кисть", "Поворот кисти"]

arduino = None


# ---------------- СОСТОЯНИЕ ----------------

class State:
    angles = [90] * 6              # 0-4 — оси, 5 — захват
    points = []                    # точки программы
    selected_point = -1
    manual_speed = 50
    auto_speed = 30
    loop = True
    running = False
    run_index = 0
    run_job = None
    mode = "MANUAL"                # MANUAL / AUTO


st = State()

# виджеты (заполняются при построении интерфейса)
axis_value_labels = []
axis_minus_btns = []
axis_plus_btns = []
gripper_var = None
gripper_canvas = None
gripper_status_label = None
gripper_switch_cb = None
status_label = None
mode_badge = None
program_tree = None
progress_bar = None
progress_label = None
log_text = None
manual_speed_lbl = None
auto_speed_lbl = None
btn_run = None
btn_stop = None
auto_badge = None
detail_name = None
detail_pause = None
detail_enabled = None
notebook = None
tab_manual = None
tab_program = None


# ---------------- ЛОГ ----------------

def log(msg, kind="info"):
    try:
        ts = datetime.now().strftime("%H:%M:%S")
        log_text.configure(state="normal")
        log_text.insert("end", f"[{ts}] {msg}\n", kind)
        log_text.see("end")
        log_text.configure(state="disabled")
    except Exception:
        pass


# ---------------- ПРОТОКОЛ / СВЯЗЬ ----------------

def is_connected():
    return arduino is not None and arduino.is_open


def refresh_ports():
    ports = serial.tools.list_ports.comports()
    names = [p.device for p in ports]
    port_box["values"] = names
    if names and port_box.get() not in names:
        port_box.set(names[0])


def connect_arduino():
    global arduino

    if is_connected():
        try:
            stop_program(silent=True)
            arduino.close()
        except Exception:
            pass
        arduino = None
        status_label.config(text="● Не подключено", foreground=ERR_COLOR)
        btn_connect.config(text="Подключить")
        log("Отключено от Arduino")
        return

    port = port_box.get()
    if not port:
        messagebox.showwarning("Внимание", "Выбери COM-порт")
        return

    try:
        arduino = serial.Serial(port, BAUDRATE, timeout=0.1, write_timeout=1)
        status_label.config(text=f"● Подключено: {port}", foreground=OK_COLOR)
        btn_connect.config(text="Отключить")
        log(f"Подключено: {port} @ {BAUDRATE}")
        send_command(f"A,{st.manual_speed}")
        root.after(200, read_arduino)
    except Exception as error:
        arduino = None
        status_label.config(text="● Не подключено", foreground=ERR_COLOR)
        messagebox.showerror("Ошибка подключения", str(error))
        log(f"Ошибка подключения: {error}", "err")


def read_arduino():
    if is_connected():
        try:
            while arduino.in_waiting:
                line = arduino.readline().decode("utf-8", errors="ignore").strip()
                if line:
                    log(f"Arduino ← {line}", "rx")
        except Exception:
            pass
    if root.winfo_exists():
        root.after(150, read_arduino)


def send_command(command):
    if not is_connected():
        return False
    try:
        arduino.write((command + "\n").encode("utf-8"))
        log(f"→ {command}", "tx")
        return True
    except Exception as error:
        messagebox.showerror("Ошибка отправки", str(error))
        return False


def send_all_angles():
    send_command("P," + ",".join(str(v) for v in st.angles))


def send_speed():
    speed = st.manual_speed if st.mode == "MANUAL" else st.auto_speed
    send_command(f"A,{int(speed)}")


# ---------------- УПРАВЛЕНИЕ ОСЯМИ ----------------

def clamp_angle(value):
    return max(MIN_ANGLE, min(MAX_ANGLE, value))


def update_axis_labels():
    for i in range(NUM_AXES):
        axis_value_labels[i].config(text=f"{st.angles[i]}°")
    update_gripper_ui()


def update_gripper_ui():
    opened = st.angles[GRIPPER_INDEX] >= 90
    gripper_var.set(1 if opened else 0)
    draw_gripper(opened)
    gripper_status_label.config(
        text="Открыт" if opened else "Закрыт",
        foreground=OK_COLOR if opened else ERR_COLOR)


def change_angle(index, delta):
    """Мгновенное движение оси (ручной режим)."""
    new_angle = clamp_angle(st.angles[index] + delta)
    if new_angle == st.angles[index]:
        return
    st.angles[index] = new_angle
    axis_value_labels[index].config(text=f"{new_angle}°")
    send_command(f"M,{index + 1},{new_angle}")


def set_gripper(opened):
    st.angles[GRIPPER_INDEX] = GRIPPER_OPEN_ANGLE if opened else GRIPPER_CLOSE_ANGLE
    update_gripper_ui()
    send_command(f"G,{st.angles[GRIPPER_INDEX]}")


def on_gripper_switch():
    set_gripper(bool(gripper_var.get()))


# ---------------- ТУМБЛЕР ЗАХВАТА (canvas) ----------------

def draw_gripper(opened):
    c = gripper_canvas
    c.delete("all")
    w, h = 64, 32
    track = OK_COLOR if opened else "#c9ced8"
    # скруглённая дорожка: два круга по краям + прямоугольник между ними
    r = h // 2 - 2
    c.create_oval(2, 2, 2 + 2 * r, h - 2, fill=track, outline="")
    c.create_oval(w - 2 - 2 * r, 2, w - 2, h - 2, fill=track, outline="")
    c.create_rectangle(r + 2, 2, w - r - 2, h - 2, fill=track, outline="")
    x = w - 2 - r if opened else 2 + r
    c.create_oval(x - r + 3, h // 2 - r + 3, x + r - 3, h // 2 + r - 3,
                  fill="white", outline="")


# ---------------- ХРАНЕНИЕ ПРОГРАММЫ ----------------

def next_id():
    return max((p["id"] for p in st.points), default=0) + 1


def make_point(name, angles, gripper_open, pause=1.0):
    return {
        "id": next_id(),
        "name": name,
        "angles": [clamp_angle(int(a)) for a in angles[:NUM_AXES]],
        "gripper": "open" if gripper_open else "close",
        "pause": float(pause),
        "enabled": True,
    }


def save_program():
    data = {
        "version": 2,
        "settings": {
            "manual_speed": st.manual_speed,
            "auto_speed": st.auto_speed,
            "loop": st.loop,
        },
        "points": st.points,
    }
    try:
        if os.path.exists(PROGRAM_FILE):
            shutil.copyfile(PROGRAM_FILE, BACKUP_FILE)
        with open(PROGRAM_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as error:
        messagebox.showerror("Ошибка сохранения", str(error))


def normalize_point(raw):
    if not isinstance(raw, dict):
        return None
    angles = raw.get("angles")
    if not isinstance(angles, list) or len(angles) < NUM_AXES:
        return None
    g = raw.get("gripper", "open")
    if isinstance(g, (int, float)):          # угол захвата
        g = "open" if g >= 90 else "close"
    try:
        pause = float(raw.get("pause", 1.0))
    except (TypeError, ValueError):
        pause = 1.0
    return {
        "id": int(raw.get("id", 0)),
        "name": str(raw.get("name", "Точка")),
        "angles": [clamp_angle(int(a)) for a in angles[:NUM_AXES]],
        "gripper": "open" if str(g).lower().startswith("o") else "close",
        "pause": max(0.0, pause),
        "enabled": bool(raw.get("enabled", True)),
    }


def load_program():
    loaded_from = None

    if os.path.exists(PROGRAM_FILE):
        try:
            with open(PROGRAM_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            pts = data.get("points", [])
            st.points = [p for p in (normalize_point(r) for r in pts) if p]
            settings = data.get("settings", {})
            st.manual_speed = int(settings.get("manual_speed", st.manual_speed))
            st.auto_speed = int(settings.get("auto_speed", st.auto_speed))
            st.loop = bool(settings.get("loop", st.loop))
            for k, p in enumerate(st.points, 1):
                p["id"] = k
            loaded_from = PROGRAM_FILE
        except Exception as error:
            messagebox.showerror("Ошибка загрузки", str(error))
            st.points = []

    elif os.path.exists(LEGACY_FILE):
        # Автоимпорт старого формата robot_positions.json
        try:
            with open(LEGACY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_list = []
            if isinstance(data, dict):
                for name, values in data.items():
                    if isinstance(values, list) and len(values) == 6:
                        raw_list.append({"name": name, "angles": values[:5],
                                         "gripper": values[5]})
            elif isinstance(data, list):
                for values in data:
                    if isinstance(values, list) and len(values) == 6:
                        raw_list.append({"name": "", "angles": values[:5],
                                         "gripper": values[5]})
            st.points = []
            for i, raw in enumerate(raw_list, 1):
                p = normalize_point(raw)
                if p:
                    p["id"] = i
                    if not p["name"]:
                        p["name"] = f"Позиция {i}"
                    st.points.append(p)
            loaded_from = LEGACY_FILE
            save_program()
        except Exception as error:
            messagebox.showerror("Ошибка импорта старых позиций", str(error))

    if loaded_from:
        log(f"Загружено точек: {len(st.points)} ({loaded_from})")
        if loaded_from == LEGACY_FILE:
            log("Старый формат robot_positions.json импортирован "
                "в robot_program.json", "rx")


def export_program():
    path = filedialog.asksaveasfilename(
        title="Экспорт программы",
        defaultextension=".json",
        filetypes=[("JSON", "*.json")],
        initialfile="robot_program_export.json",
    )
    if not path:
        return
    try:
        data = {
            "version": 2,
            "settings": {"manual_speed": st.manual_speed,
                         "auto_speed": st.auto_speed, "loop": st.loop},
            "points": st.points,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        log(f"Программа экспортирована: {path}")
    except Exception as error:
        messagebox.showerror("Ошибка экспорта", str(error))


def import_program():
    path = filedialog.askopenfilename(
        title="Импорт программы", filetypes=[("JSON", "*.json")])
    if not path:
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        pts = data.get("points", data if isinstance(data, list) else [])
        imported = [p for p in (normalize_point(r) for r in pts) if p]
        if not imported:
            raise ValueError("В файле нет корректных точек")
        for k, p in enumerate(imported, 1):
            p["id"] = k
        st.points = imported
        save_program()
        refresh_tree()
        log(f"Импортировано точек: {len(imported)}")
    except Exception as error:
        messagebox.showerror("Ошибка импорта", str(error))


# ---------------- ТАБЛИЦА ТОЧЕК ----------------

def point_to_angles6(p):
    g = GRIPPER_OPEN_ANGLE if p["gripper"] == "open" else GRIPPER_CLOSE_ANGLE
    return list(p["angles"]) + [g]


def refresh_tree():
    program_tree.delete(*program_tree.get_children())
    for i, p in enumerate(st.points):
        tag = ""
        if st.running and i == min(st.run_index, len(st.points) - 1):
            tag = "active"
        elif not p["enabled"]:
            tag = "off"
        grip = "откр." if p["gripper"] == "open" else "закр."
        program_tree.insert(
            "", "end", iid=str(i),
            values=(p["id"], p["name"], "✓" if p["enabled"] else "—",
                    " ".join(map(str, p["angles"])), grip, f"{p['pause']:.1f}"),
            tags=(tag,),
        )


def on_tree_select(event=None):
    sel = program_tree.selection()
    if not sel:
        return
    idx = int(sel[0])
    if idx >= len(st.points):
        return
    st.selected_point = idx
    p = st.points[idx]
    st.angles = point_to_angles6(p)
    update_axis_labels()
    detail_name.config(text=p["name"])
    detail_pause.set(f"{p['pause']:.1f}")
    detail_enabled.set(p["enabled"])


def on_tree_double_click(event):
    row = program_tree.identify_row(event.y)
    if row:
        goto_point(int(row))


def apply_pause():
    if st.selected_point < 0:
        return
    try:
        v = float(detail_pause.get())
        st.points[st.selected_point]["pause"] = max(0.0, v)
        save_program()
        refresh_tree()
    except ValueError:
        detail_pause.set("1.0")


def toggle_point_enabled():
    if st.selected_point < 0:
        return
    st.points[st.selected_point]["enabled"] = detail_enabled.get()
    save_program()
    refresh_tree()


def add_point():
    name = simple_input_dialog("Новая точка", "Название точки:",
                               f"Точка {next_id()}")
    if name is None:
        return
    p = make_point(name, st.angles, st.angles[GRIPPER_INDEX] >= 90,
                   pause=float(detail_pause.get() or 1.0))
    st.points.append(p)
    save_program()
    refresh_tree()
    select_tree_row(len(st.points) - 1)
    log(f"Добавлена точка {p['id']} «{name}»")


def edit_point(index):
    p = st.points[index]
    name = simple_input_dialog("Переименовать точку", "Название точки:",
                               p["name"])
    if name is None:
        return
    p["name"] = name
    save_program()
    refresh_tree()
    detail_name.config(text=name)


def delete_point():
    sel = program_tree.selection()
    if not sel:
        messagebox.showwarning("Внимание", "Выбери точку для удаления")
        return
    idx = int(sel[0])
    p = st.points[idx]
    if messagebox.askyesno("Удаление",
                           f"Удалить точку {p['id']} «{p['name']}»?"):
        del st.points[idx]
        for k, q in enumerate(st.points, 1):
            q["id"] = k
        st.selected_point = -1
        save_program()
        refresh_tree()


def move_point(direction):
    idx = st.selected_point
    if idx < 0:
        return
    j = idx + direction
    if j < 0 or j >= len(st.points):
        return
    st.points[idx], st.points[j] = st.points[j], st.points[idx]
    for k, p in enumerate(st.points, 1):
        p["id"] = k
    save_program()
    refresh_tree()
    select_tree_row(j)


def duplicate_point():
    idx = st.selected_point
    if idx < 0:
        messagebox.showwarning("Внимание", "Выбери точку")
        return
    src = st.points[idx]
    p = make_point(src["name"] + " (копия)", src["angles"],
                   src["gripper"] == "open", src["pause"])
    st.points.insert(idx + 1, p)
    for k, q in enumerate(st.points, 1):
        q["id"] = k
    save_program()
    refresh_tree()
    select_tree_row(idx + 1)


def select_tree_row(index):
    program_tree.selection_set(str(index))
    on_tree_select()


# ---------------- ВСПОМОГАТЕЛЬНЫЙ ДИАЛОГ ----------------

def simple_input_dialog(title, label, initial=""):
    dlg = tk.Toplevel(root)
    dlg.title(title)
    dlg.geometry("340x140")
    dlg.transient(root)
    dlg.resizable(False, False)
    result = {}

    ttk.Label(dlg, text=label).pack(anchor="w", padx=15, pady=(14, 2))
    entry = ttk.Entry(dlg, width=40, font=("Segoe UI", 11))
    entry.insert(0, initial)
    entry.pack(padx=15)
    entry.select_range(0, "end")
    entry.focus_set()

    def ok(event=None):
        text = entry.get().strip()
        result["value"] = text if text else None
        dlg.destroy()

    def cancel():
        result["value"] = None
        dlg.destroy()

    btns = ttk.Frame(dlg)
    btns.pack(pady=12)
    ttk.Button(btns, text="ОК", command=ok).pack(side="left", padx=6)
    ttk.Button(btns, text="Отмена", command=cancel).pack(side="left", padx=6)
    dlg.bind("<Return>", ok)
    dlg.bind("<Escape>", lambda e: cancel())
    dlg.protocol("WM_DELETE_WINDOW", cancel)
    root.wait_window(dlg)
    return result.get("value", None)


# ---------------- РЕЖИМЫ РАБОТЫ ----------------

def set_axes_enabled(enabled):
    state = "normal" if enabled else "disabled"
    for b in axis_minus_btns + axis_plus_btns:
        b.config(state=state)
    gripper_switch_cb.config(state=state)


def set_mode(mode):
    if st.running:
        messagebox.showwarning("Внимание",
                               "Сначала останови выполнение программы")
        return
    st.mode = mode
    if mode == "MANUAL":
        mode_badge.config(text="РУЧНОЙ РЕЖИМ", bg=ACCENT)
        notebook.select(tab_manual)
        set_axes_enabled(True)
        manual_speed_lbl.config(text=f"{manual_scale.get()}%")
    else:
        mode_badge.config(text="АВТОМАТИЧЕСКИЙ РЕЖИМ", bg="#8e44ad")
        notebook.select(tab_program)
        set_axes_enabled(False)
        auto_speed_lbl.config(text=f"{auto_scale.get()}%")
    send_speed()
    log(f"Режим: {'ручной' if mode == 'MANUAL' else 'автоматический'}")


def on_mode_radio():
    set_mode(mode_var.get())


def on_manual_speed(val):
    st.manual_speed = int(float(val))
    manual_speed_lbl.config(text=f"{st.manual_speed}%")
    if st.mode == "MANUAL":
        send_command(f"A,{st.manual_speed}")
    save_program()


def on_auto_speed(val):
    st.auto_speed = int(float(val))
    auto_speed_lbl.config(text=f"{st.auto_speed}%")
    if st.mode == "AUTO":
        send_command(f"A,{st.auto_speed}")
    save_program()


def on_loop_toggle():
    st.loop = loop_var.get()
    save_program()
    log(f"Зацикливание: {'вкл' if st.loop else 'выкл'}")


# ---------------- ВЫПОЛНЕНИЕ ПРОГРАММЫ ----------------

def goto_point(index):
    if index < 0 or index >= len(st.points):
        return
    p = st.points[index]
    st.angles = point_to_angles6(p)
    update_axis_labels()
    send_all_angles()
    log(f"Переход к точке {p['id']} «{p['name']}»")


def start_program():
    if st.running:
        return
    if not is_connected():
        messagebox.showwarning("Внимание", "Сначала подключи Arduino")
        return
    active = [i for i, p in enumerate(st.points) if p["enabled"]]
    if not active:
        messagebox.showwarning("Внимание",
                               "Нет включённых точек. Добавь точки и включи их.")
        return

    send_speed()
    st.running = True
    st.run_index = 0
    btn_run.config(state="disabled")
    btn_stop.config(state="normal")
    progress_bar["maximum"] = len(st.points)
    auto_badge.config(text="ВЫПОЛНЕНИЕ", bg=OK_COLOR, fg="white")
    log(f"▶ Запуск программы: {len(active)} активных точек, "
        f"скорость {st.auto_speed}%, цикл: {'да' if st.loop else 'нет'}")
    run_step()


def run_step():
    if not st.running:
        return
    if st.run_index >= len(st.points):
        if st.loop:
            st.run_index = 0
        else:
            finish_program()
            return

    p = st.points[st.run_index]
    if p["enabled"]:
        st.angles = point_to_angles6(p)
        update_axis_labels()
        send_all_angles()
        log(f"▶ Точка {p['id']} «{p['name']}»", "rx")
    else:
        log(f"⤳ Точка {p['id']} пропущена (выключена)")

    refresh_tree()
    progress_bar["value"] = st.run_index + 1
    progress_label.config(
        text=f"Шаг {st.run_index + 1} / {len(st.points)}: {p['name']}")

    st.run_index += 1
    delay_ms = max(50, int(max(0.0, p["pause"]) * 1000))
    st.run_job = root.after(delay_ms, run_step)


def stop_program(silent=False):
    if st.run_job is not None:
        try:
            root.after_cancel(st.run_job)
        except Exception:
            pass
        st.run_job = None

    was_running = st.running
    st.running = False

    if was_running and not silent:
        send_command("STOP")
        log("■ Программа остановлена", "err")

    try:
        btn_run.config(state="normal")
        btn_stop.config(state="disabled")
        auto_badge.config(text="ОСТАНОВЛЕНО", bg=ERR_COLOR, fg="white")
        progress_label.config(text="Программа остановлена")
        refresh_tree()
    except Exception:
        pass


def finish_program():
    st.running = False
    st.run_job = None
    btn_run.config(state="normal")
    btn_stop.config(state="disabled")
    auto_badge.config(text="ЗАВЕРШЕНО", bg=ACCENT, fg="white")
    progress_label.config(text="Программа выполнена ✔")
    log("✔ Программа завершена")
    refresh_tree()


# ---------------- ЗАКРЫТИЕ ----------------

def close_program():
    stop_program(silent=True)
    save_program()
    if arduino is not None:
        try:
            arduino.close()
        except Exception:
            pass
    root.destroy()


# ================================================================
#                       ИНТЕРФЕЙС
# ================================================================

root = tk.Tk()
root.title("RoboArm Control Studio")
root.geometry("1120x760")
root.minsize(980, 640)
root.configure(bg=BG)

# ---------- Стили ----------
style = ttk.Style(root)
try:
    style.theme_use("clam")
except Exception:
    pass

style.configure(".", background=BG, font=("Segoe UI", 10))
style.configure("TNotebook", background=BG, borderwidth=0,
                tabmargins=(12, 8, 12, 0))
style.configure("TNotebook.Tab", font=("Segoe UI Semibold", 11),
                padding=(22, 9), background="#dde3ef", foreground="#4a5568")
style.map("TNotebook.Tab",
          background=[("selected", CARD)],
          foreground=[("selected", ACCENT)],
          expand=[("selected", (0, 0, 0, 2))])
style.configure("Card.TFrame", background=CARD)
style.configure("TLabel", background=BG)
style.configure("Treeview", font=("Segoe UI", 10), rowheight=30,
                background=CARD, fieldbackground=CARD, bordercolor=BORDER)
style.configure("Treeview.Heading", font=("Segoe UI Semibold", 10),
                background="#f2f5fa", relief="flat")
style.map("Treeview", background=[("selected", "#dbe4ff")])
style.configure("TSpinbox", font=("Consolas", 11))

root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))

SMALL_BTN = dict(font=("Segoe UI", 10), bg="#eef1f7", fg="#2d3748",
                 activebackground="#dde3ef", relief="flat", cursor="hand2",
                 padx=8, pady=5)


def card(parent, title):
    outer = tk.Frame(parent, bg=BORDER)
    inner = tk.Frame(outer, bg=CARD)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    if title:
        tk.Label(inner, text=title, bg=CARD, fg="#2d3748",
                 font=("Segoe UI Semibold", 11)).pack(anchor="w",
                                                      padx=14, pady=(10, 4))
    return inner


# ---------- Верхняя панель ----------
header = tk.Frame(root, bg="#1f2937")
header.pack(fill="x")

tk.Label(header, text="🦾  RoboArm Control Studio", bg="#1f2937",
         fg="white", font=("Segoe UI Semibold", 15)).pack(side="left",
                                                          padx=16, pady=10)

mode_badge = tk.Label(header, text="РУЧНОЙ РЕЖИМ", bg=ACCENT, fg="white",
                      font=("Segoe UI Semibold", 10), padx=14, pady=5)
mode_badge.pack(side="right", padx=12, pady=10)

conn_frame = tk.Frame(header, bg="#1f2937")
conn_frame.pack(side="right", padx=6)

port_box = ttk.Combobox(conn_frame, width=11, state="readonly")
port_box.pack(side="left", padx=4, pady=10)

ttk.Button(conn_frame, text="⟳", width=3,
           command=refresh_ports).pack(side="left", padx=2)

btn_connect = ttk.Button(conn_frame, text="Подключить", width=11,
                         command=connect_arduino)
btn_connect.pack(side="left", padx=4)

status_label = tk.Label(conn_frame, text="● Не подключено", bg="#1f2937",
                        fg=ERR_COLOR, font=("Segoe UI", 10))
status_label.pack(side="left", padx=8)

# ---------- Переключатель режима ----------
moderow = tk.Frame(root, bg=BG)
moderow.pack(fill="x", padx=14, pady=(10, 2))

ttk.Label(moderow, text="Режим работы:").pack(side="left", padx=(2, 8))

mode_var = tk.StringVar(value="MANUAL")
rb_manual = ttk.Radiobutton(moderow, text="🖐  Ручной", variable=mode_var,
                            value="MANUAL", command=on_mode_radio)
rb_auto = ttk.Radiobutton(moderow, text="🤖  Автоматический",
                          variable=mode_var, value="AUTO",
                          command=on_mode_radio)
rb_manual.pack(side="left", padx=4)
rb_auto.pack(side="left", padx=4)

# ---------- Вкладки ----------
notebook = ttk.Notebook(root)
notebook.pack(fill="both", expand=True, padx=14, pady=8)

tab_manual = ttk.Frame(notebook, style="Card.TFrame", padding=14)
tab_program = ttk.Frame(notebook, style="Card.TFrame", padding=10)
tab_log = ttk.Frame(notebook, style="Card.TFrame", padding=10)

notebook.add(tab_manual, text="  Управление осями  ")
notebook.add(tab_program, text="  Программа робота  ")
notebook.add(tab_log, text="  Журнал / Настройки  ")

# ================= ВКЛАДКА: УПРАВЛЕНИЕ ОСЯМИ =================

grid_holder = tk.Frame(tab_manual, bg=CARD)
grid_holder.pack(fill="both", expand=True)
grid_holder.columnconfigure(0, weight=1)
grid_holder.columnconfigure(1, weight=1)
grid_holder.rowconfigure(0, weight=1)

# --- карточка осей ---
axes_card = card(grid_holder,
                 "Оси манипулятора   (шаг ±5°, диапазон 0–180°, "
                 "движение мгновенное)")
axes_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7), pady=4)

for i in range(NUM_AXES):
    row = tk.Frame(axes_card, bg=CARD)
    row.pack(fill="x", padx=14, pady=6)

    tk.Label(row, text=f"Ось {i + 1}", bg=CARD, fg="#2d3748",
             font=("Segoe UI Semibold", 10), width=7,
             anchor="w").pack(side="left")
    tk.Label(row, text=AXIS_NAMES[i], bg=CARD, fg=MUTED,
             font=("Segoe UI", 9), width=15, anchor="w").pack(side="left")

    b_minus = tk.Button(row, text="−", font=("Segoe UI", 13, "bold"),
                        width=3, bg="#eef1f7", fg="#2d3748",
                        activebackground="#dde3ef", relief="flat",
                        cursor="hand2",
                        command=lambda idx=i: change_angle(idx, -STEP))
    b_minus.pack(side="left", padx=(6, 2), ipady=2)
    axis_minus_btns.append(b_minus)

    lbl = tk.Label(row, text=f"{st.angles[i]}°", bg=CARD, fg=ACCENT,
                   font=("Consolas", 14, "bold"), width=5, anchor="center")
    lbl.pack(side="left", padx=4)
    axis_value_labels.append(lbl)

    b_plus = tk.Button(row, text="+", font=("Segoe UI", 13, "bold"),
                       width=3, bg="#eef1f7", fg="#2d3748",
                       activebackground="#dde3ef", relief="flat",
                       cursor="hand2",
                       command=lambda idx=i: change_angle(idx, STEP))
    b_plus.pack(side="left", padx=2, ipady=2)
    axis_plus_btns.append(b_plus)

# --- правая колонка ---
right_col = tk.Frame(grid_holder, bg=CARD)
right_col.grid(row=0, column=1, sticky="nsew", padx=(7, 0), pady=4)

grip_card = card(right_col, "Захват (ось 6)")
grip_card.pack(fill="x", pady=(0, 8))

grow = tk.Frame(grip_card, bg=CARD)
grow.pack(fill="x", padx=14, pady=10)

tk.Label(grow, text="Закрыто", bg=CARD, fg=ERR_COLOR,
         font=("Segoe UI Semibold", 10)).pack(side="left")

gripper_canvas = tk.Canvas(grow, width=64, height=32, bg=CARD,
                           highlightthickness=0)
gripper_canvas.pack(side="left", padx=12)

gripper_var = tk.IntVar(value=1)
gripper_switch_cb = tk.Checkbutton(grow, text="Открыт", variable=gripper_var,
                                   command=on_gripper_switch, bg=CARD,
                                   activebackground=CARD,
                                   font=("Segoe UI Semibold", 10),
                                   selectcolor="#e8f5ec", cursor="hand2")
gripper_switch_cb.pack(side="left")

gripper_status_label = tk.Label(grow, text="Открыт", bg=CARD, fg=OK_COLOR,
                                font=("Segoe UI Semibold", 11))
gripper_status_label.pack(side="right")

speed_card = card(right_col, "Скорость ручного режима")
speed_card.pack(fill="x", pady=(0, 8))

srow = tk.Frame(speed_card, bg=CARD)
srow.pack(fill="x", padx=14, pady=(10, 0))

manual_scale = tk.Scale(srow, from_=1, to=100, orient="horizontal",
                        showvalue=0, length=220, bg=CARD,
                        troughcolor="#e2e8f2", highlightthickness=0,
                        sliderrelief="flat", bd=0, command=on_manual_speed)
manual_scale.set(st.manual_speed)
manual_scale.pack(side="left")

manual_speed_lbl = tk.Label(srow, text=f"{st.manual_speed}%", bg=CARD,
                            fg=ACCENT, font=("Consolas", 12, "bold"), width=5)
manual_speed_lbl.pack(side="left", padx=8)

tk.Label(speed_card, text="Медленно                                    Быстро",
         bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", padx=16,
                                                       pady=(0, 8))

apply_card = card(right_col, None)
apply_card.pack(fill="x")

tk.Button(apply_card, text="⚙  ПРИМЕНИТЬ ВСЕ УГЛЫ",
          font=("Segoe UI Semibold", 11), bg=ACCENT, fg="white",
          activebackground="#3b56d4", activeforeground="white",
          relief="flat", cursor="hand2", padx=10, pady=8,
          command=lambda: (send_all_angles(),
                           log("Команда P отправлена (все оси)")))\
    .pack(fill="x", padx=14, pady=12)

tk.Button(apply_card, text="💾  Сохранить текущее положение как точку",
          command=add_point, **SMALL_BTN).pack(fill="x", padx=14, pady=(0, 12))

# ================= ВКЛАДКА: ПРОГРАММА РОБОТА =================

prog_outer = tk.Frame(tab_program, bg=CARD)
prog_outer.pack(fill="both", expand=True)
prog_outer.columnconfigure(0, weight=3)
prog_outer.columnconfigure(1, weight=2)
prog_outer.rowconfigure(0, weight=1)

# --- таблица точек ---
tree_card = card(prog_outer,
                 "Точки программы   (двойной клик — перейти к точке)")
tree_card.grid(row=0, column=0, sticky="nsew", padx=(0, 7), pady=4)

columns = ("id", "name", "en", "angles", "grip", "pause")
program_tree = ttk.Treeview(tree_card, columns=columns, show="headings",
                            selectmode="browse")
program_tree.heading("id", text="#")
program_tree.heading("name", text="Название")
program_tree.heading("en", text="Вкл")
program_tree.heading("angles", text="Углы осей 1–5")
program_tree.heading("grip", text="Захват")
program_tree.heading("pause", text="Пауза, с")
program_tree.column("id", width=40, anchor="center")
program_tree.column("name", width=150)
program_tree.column("en", width=48, anchor="center")
program_tree.column("angles", width=170, anchor="center")
program_tree.column("grip", width=70, anchor="center")
program_tree.column("pause", width=70, anchor="center")

program_tree.tag_configure("off", foreground="#a0aec0")
program_tree.tag_configure("active", background="#fff3cd")

scroll = ttk.Scrollbar(tree_card, orient="vertical",
                       command=program_tree.yview)
program_tree.configure(yscrollcommand=scroll.set)
program_tree.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=6)
scroll.pack(side="left", fill="y", pady=6)

program_tree.bind("<<TreeviewSelect>>", on_tree_select)
program_tree.bind("<Double-1>", on_tree_double_click)

# --- карточка запуска (под таблицей) ---
auto_card = card(prog_outer, None)
auto_card.grid(row=1, column=0, sticky="ew", padx=(0, 7), pady=(4, 0))

arow = tk.Frame(auto_card, bg=CARD)
arow.pack(fill="x", padx=14, pady=10)

tk.Label(arow, text="Скорость (авто):", bg=CARD, fg="#4a5568",
         font=("Segoe UI", 10)).pack(side="left")

auto_scale = tk.Scale(arow, from_=1, to=100, orient="horizontal",
                      showvalue=0, length=170, bg=CARD, troughcolor="#d6ecd9",
                      highlightthickness=0, sliderrelief="flat", bd=0,
                      command=on_auto_speed)
auto_scale.set(st.auto_speed)
auto_scale.pack(side="left", padx=8)

auto_speed_lbl = tk.Label(arow, text=f"{st.auto_speed}%", bg=CARD,
                          fg=OK_COLOR, font=("Consolas", 12, "bold"), width=5)
auto_speed_lbl.pack(side="left", padx=4)

loop_var = tk.BooleanVar(value=st.loop)
tk.Checkbutton(arow, text="Зациклить", variable=loop_var, bg=CARD,
               activebackground=CARD, font=("Segoe UI", 10),
               selectcolor="#e8f5ec", cursor="hand2",
               command=on_loop_toggle).pack(side="left", padx=12)

auto_badge = tk.Label(arow, text="ГОТОВ", bg="#eef1f7", fg="#4a5568",
                      font=("Segoe UI Semibold", 10), padx=12, pady=5)
auto_badge.pack(side="right")

btn_run = tk.Button(arow, text="▶  ЗАПУСТИТЬ ПРОГРАММУ",
                    font=("Segoe UI Semibold", 11), bg=OK_COLOR, fg="white",
                    activebackground="#15803d", activeforeground="white",
                    relief="flat", cursor="hand2", padx=14, pady=6,
                    command=start_program)
btn_run.pack(side="right", padx=6)

btn_stop = tk.Button(arow, text="■  СТОП", font=("Segoe UI Semibold", 11),
                     bg=ERR_COLOR, fg="white", activebackground="#b91c1c",
                     activeforeground="white", relief="flat", cursor="hand2",
                     padx=14, pady=6, state="disabled", command=stop_program)
btn_stop.pack(side="right", padx=6)

prow = tk.Frame(auto_card, bg=CARD)
prow.pack(fill="x", padx=14, pady=(0, 10))

progress_bar = ttk.Progressbar(prow, orient="horizontal", mode="determinate")
progress_bar.pack(side="left", fill="x", expand=True)
progress_label = tk.Label(prow, text="Программа не запущена", bg=CARD,
                          fg=MUTED, font=("Segoe UI", 9), width=34,
                          anchor="e")
progress_label.pack(side="left", padx=10)

# --- панель редактирования выбранной точки ---
edit_card = card(prog_outer, "Выбранная точка")
edit_card.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(7, 0), pady=4)

detail_name = tk.Label(edit_card, text="—", bg=CARD, fg="#2d3748",
                       font=("Segoe UI Semibold", 13), anchor="w")
detail_name.pack(fill="x", padx=14, pady=(6, 4))

det = tk.Frame(edit_card, bg=CARD)
det.pack(fill="x", padx=14)

tk.Label(det, text="Пауза после точки (с):", bg=CARD, fg="#4a5568",
         font=("Segoe UI", 10)).grid(row=0, column=0, sticky="w", pady=4)
detail_pause = tk.StringVar(value="1.0")
ttk.Spinbox(det, from_=0.0, to=60.0, increment=0.5, width=8,
            textvariable=detail_pause,
            command=apply_pause).grid(row=0, column=1, padx=8)

detail_enabled = tk.BooleanVar(value=True)
tk.Checkbutton(det, text="Точка активна", variable=detail_enabled,
               command=toggle_point_enabled, bg=CARD,
               activebackground=CARD, font=("Segoe UI", 10),
               selectcolor="#e8f5ec", cursor="hand2")\
    .grid(row=1, column=0, columnspan=2, sticky="w", pady=4)

btn_grid = tk.Frame(edit_card, bg=CARD)
btn_grid.pack(fill="x", padx=10, pady=8)

tk.Button(btn_grid, text="✏ Переименовать",
          command=lambda: st.selected_point >= 0 and
          edit_point(st.selected_point), **SMALL_BTN)\
    .grid(row=0, column=0, padx=4, pady=4, sticky="ew")
tk.Button(btn_grid, text="⧉ Дублировать", command=duplicate_point,
          **SMALL_BTN).grid(row=0, column=1, padx=4, pady=4, sticky="ew")
tk.Button(btn_grid, text="▲ Выше", command=lambda: move_point(-1),
          **SMALL_BTN).grid(row=1, column=0, padx=4, pady=4, sticky="ew")
tk.Button(btn_grid, text="▼ Ниже", command=lambda: move_point(1),
          **SMALL_BTN).grid(row=1, column=1, padx=4, pady=4, sticky="ew")
tk.Button(btn_grid, text="🗑 Удалить", command=delete_point,
          **{**SMALL_BTN, "bg": "#fdecea", "fg": ERR_COLOR,
             "activebackground": "#fbd5d5"})\
    .grid(row=2, column=0, columnspan=2, padx=4, pady=4, sticky="ew")
btn_grid.columnconfigure(0, weight=1)
btn_grid.columnconfigure(1, weight=1)

tk.Button(edit_card, text="➕ Добавить точку из текущего положения",
          command=add_point, font=("Segoe UI Semibold", 10), bg=ACCENT,
          fg="white", activebackground="#3b56d4", relief="flat",
          cursor="hand2", padx=8, pady=7).pack(fill="x", padx=14, pady=(4, 10))

# ================= ВКЛАДКА: ЖУРНАЛ / НАСТРОЙКИ =================

setts = card(tab_log, "Настройки связи и данных")
setts.pack(fill="x", pady=(0, 8))

trow = tk.Frame(setts, bg=CARD)
trow.pack(fill="x", padx=14, pady=8)
tk.Label(trow,
         text=f"Порт: {BAUDRATE} бод, 6 сервоприводов (5 осей + захват). "
              "Файл программы: robot_program.json "
              "(резервная копия: robot_program.backup.json). "
              "Старый robot_positions.json импортируется автоматически.",
         bg=CARD, fg="#4a5568", font=("Segoe UI", 10), wraplength=900,
         justify="left").pack(anchor="w")

io_row = tk.Frame(setts, bg=CARD)
io_row.pack(fill="x", padx=14, pady=(0, 10))
tk.Button(io_row, text="📤 Экспорт программы…", command=export_program,
          **SMALL_BTN).pack(side="left", padx=(0, 8))
tk.Button(io_row, text="📥 Импорт программы…", command=import_program,
          **SMALL_BTN).pack(side="left")

log_card = card(tab_log, "Журнал обмена")
log_card.pack(fill="both", expand=True)

log_text = tk.Text(log_card, height=10, font=("Consolas", 10), bg="#0f172a",
                   fg="#cbd5e1", insertbackground="white", relief="flat",
                   state="disabled", wrap="word")
log_text.pack(fill="both", expand=True, padx=10, pady=(0, 10))
log_text.tag_configure("tx", foreground="#7dd3fc")
log_text.tag_configure("rx", foreground="#86efac")
log_text.tag_configure("err", foreground="#fca5a5")
log_text.tag_configure("info", foreground="#cbd5e1")


# ---------- Инициализация ----------
load_program()
refresh_tree()
update_axis_labels()
refresh_ports()
log("Приложение готово к работе")

root.protocol("WM_DELETE_WINDOW", close_program)
root.mainloop()
