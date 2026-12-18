import tkinter as tk
from tkinter import ttk, messagebox
import serial
import serial.tools.list_ports
import json
import os

NUM_SERVOS = 6
GRIPPER_INDEX = NUM_SERVOS - 1   # 6-я ось — это захват
BAUDRATE = 9600
POSITIONS_FILE = "robot_positions.json"

STEP = 5          # шаг изменения угла кнопками +/-
MIN_ANGLE = 0
MAX_ANGLE = 180

GRIPPER_OPEN = 180
GRIPPER_CLOSE = 0

arduino = None

angles = [90] * NUM_SERVOS
angle_labels = []      # метки текущих углов для осей 1-5
gripper_label = None   # метка состояния захвата
gripper_state = "OPEN" # "OPEN" / "CLOSE"

positions = []

auto_running = False
auto_index = 0
auto_job = None


# ---------------- ДАННЫЕ ПОЗИЦИЙ ----------------

def load_positions():
    global positions

    if not os.path.exists(POSITIONS_FILE):
        positions = []
        return

    try:
        with open(POSITIONS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        loaded = []

        if isinstance(data, dict):
            # Поддержка старого формата
            for name, values in data.items():
                if isinstance(values, list) and len(values) == NUM_SERVOS:
                    loaded.append(values)

        elif isinstance(data, list):
            loaded = data

        positions = []

        for values in loaded:
            if isinstance(values, list) and len(values) == NUM_SERVOS:
                positions.append([
                    max(MIN_ANGLE, min(MAX_ANGLE, int(v)))
                    for v in values
                ])

        save_positions()

    except Exception as error:
        messagebox.showerror("Ошибка загрузки", str(error))
        positions = []


def save_positions():
    try:
        with open(POSITIONS_FILE, "w", encoding="utf-8") as file:
            json.dump(
                positions,
                file,
                ensure_ascii=False,
                indent=4
            )
    except Exception as error:
        messagebox.showerror("Ошибка сохранения", str(error))


def update_position_list():
    position_list.delete(0, tk.END)

    for i in range(len(positions)):
        position_list.insert(
            tk.END,
            f"Позиция {i + 1}"
        )


# ---------------- СВЯЗЬ С ARDUINO ----------------

def refresh_ports():
    ports = serial.tools.list_ports.comports()
    port_names = [port.device for port in ports]

    port_box["values"] = port_names

    if port_names and port_box.get() not in port_names:
        port_box.set(port_names[0])


def connect_arduino():
    global arduino

    if arduino is not None:
        try:
            arduino.close()
        except Exception:
            pass

        arduino = None

    port = port_box.get()

    if not port:
        messagebox.showwarning(
            "Внимание",
            "Выбери COM-порт"
        )
        return

    try:
        arduino = serial.Serial(
            port,
            BAUDRATE,
            timeout=0.1,
            write_timeout=1
        )

        status_label.config(
            text=f"Подключено: {port}",
            foreground="green"
        )

        root.after(2000, read_arduino)

    except Exception as error:
        arduino = None

        status_label.config(
            text="Нет подключения",
            foreground="red"
        )

        messagebox.showerror(
            "Ошибка подключения",
            str(error)
        )


def read_arduino():
    if arduino is not None and arduino.is_open:
        try:
            while arduino.in_waiting:
                line = arduino.readline().decode(
                    "utf-8",
                    errors="ignore"
                ).strip()

                if line:
                    status_label.config(
                        text=f"Arduino: {line}",
                        foreground="green"
                    )
        except Exception:
            pass

    if root.winfo_exists():
        root.after(100, read_arduino)


def send_command(command):
    if arduino is None or not arduino.is_open:
        return False

    try:
        arduino.write((command + "\n").encode("utf-8"))
        return True

    except Exception as error:
        messagebox.showerror(
            "Ошибка отправки",
            str(error)
        )
        return False


def send_all_angles():
    command = "P," + ",".join(str(angle) for angle in angles)
    send_command(command)


# ---------------- УПРАВЛЕНИЕ ОСЯМИ (+/-) ----------------

def update_angle_label(index):
    angle_labels[index].config(text=f"{angles[index]}°")


def change_angle(index, delta):
    new_angle = angles[index] + delta

    new_angle = max(MIN_ANGLE, min(MAX_ANGLE, new_angle))

    if new_angle == angles[index]:
        return

    angles[index] = new_angle
    update_angle_label(index)

    # Отправляем команду на движение только этой оси
    send_command(f"M,{index + 1},{new_angle}")


# ---------------- ЗАХВАТ (ТУМБЛЕР) ----------------

def set_gripper(state):
    """state: 'OPEN' или 'CLOSE'"""
    global gripper_state, angles

    gripper_state = state
    angles[GRIPPER_INDEX] = GRIPPER_OPEN if state == "OPEN" else GRIPPER_CLOSE

    if state == "OPEN":
        gripper_var.set(1)
        gripper_label.config(text="ЗАХВАТ: ОТКРЫТ", foreground="green")
        send_command(f"G,{GRIPPER_OPEN}")
    else:
        gripper_var.set(0)
        gripper_label.config(text="ЗАХВАТ: ЗАКРЫТ", foreground="red")
        send_command(f"G,{GRIPPER_CLOSE}")


def apply_angles():
    send_all_angles()


# ---------------- ПОЗИЦИИ ----------------

def add_position():
    positions.append(angles.copy())

    save_positions()
    update_position_list()

    number = len(positions)

    current_position_label.config(
        text=f"Сохранена позиция {number}"
    )


def delete_position():
    selection = position_list.curselection()

    if not selection:
        messagebox.showwarning(
            "Внимание",
            "Выбери позицию для удаления"
        )
        return

    index = selection[0]

    if messagebox.askyesno(
        "Удаление",
        f"Удалить позицию {index + 1}?"
    ):
        stop_sequence()

        del positions[index]

        save_positions()
        update_position_list()

        current_position_label.config(
            text="Позиции перенумерованы"
        )


def apply_position_values(values):
    """Загружает углы в интерфейс (кнопки +/- и тумблер захвата)."""
    global gripper_state

    for i in range(NUM_SERVOS):
        angles[i] = values[i]

    # Оси 1-5 — обновляем подписи
    for i in range(GRIPPER_INDEX):
        update_angle_label(i)

    # Захват — приводим тумблер в соответствие
    gripper_state = "OPEN" if values[GRIPPER_INDEX] >= 90 else "CLOSE"

    if gripper_state == "OPEN":
        gripper_var.set(1)
        gripper_label.config(text="ЗАХВАТ: ОТКРЫТ", foreground="green")
    else:
        gripper_var.set(0)
        gripper_label.config(text="ЗАХВАТ: ЗАКРЫТ", foreground="red")


def select_position(event=None):
    selection = position_list.curselection()

    if not selection:
        return

    index = selection[0]
    values = positions[index]

    apply_position_values(values)

    current_position_label.config(
        text=f"Выбрана позиция {index + 1}"
    )


def manual_transition():
    selection = position_list.curselection()

    if not selection:
        messagebox.showwarning(
            "Внимание",
            "Выбери позицию"
        )
        return

    stop_sequence()

    index = selection[0]
    run_position(index)


# ---------------- АВТОРЕЖИМ ----------------

def get_interval():
    try:
        value = float(interval_entry.get())

        if value <= 0:
            raise ValueError

        return value

    except ValueError:
        messagebox.showerror(
            "Ошибка",
            "Введи интервал больше 0 секунд"
        )
        return None


def run_position(index):
    if index < 0 or index >= len(positions):
        return

    values = positions[index]

    apply_position_values(values)

    send_all_angles()

    current_position_label.config(
        text=f"Текущая позиция: {index + 1}"
    )


def sequence_step():
    global auto_index, auto_job

    if not auto_running:
        return

    if not positions:
        stop_sequence()
        return

    if auto_index >= len(positions):
        auto_index = 0

    run_position(auto_index)

    auto_index += 1

    interval = get_interval()

    if interval is None:
        stop_sequence()
        return

    auto_job = root.after(
        int(interval * 1000),
        sequence_step
    )


def start_auto():
    global auto_running, auto_index

    if arduino is None or not arduino.is_open:
        messagebox.showwarning(
            "Внимание",
            "Сначала подключи Arduino"
        )
        return

    if not positions:
        messagebox.showwarning(
            "Внимание",
            "Сначала сохрани позиции"
        )
        return

    interval = get_interval()

    if interval is None:
        return

    stop_sequence()

    auto_running = True

    # Начинаем с первой позиции
    auto_index = 0

    auto_status_label.config(
        text="Автопереход включён",
        foreground="green"
    )

    sequence_step()


def stop_sequence():
    global auto_running, auto_job

    auto_running = False

    if auto_job is not None:
        try:
            root.after_cancel(auto_job)
        except Exception:
            pass

        auto_job = None

    send_command("STOP")

    auto_status_label.config(
        text="Автопереход выключен",
        foreground="red"
    )


def close_program():
    stop_sequence()

    if arduino is not None:
        try:
            arduino.close()
        except Exception:
            pass

    root.destroy()


# ---------------- ИНТЕРФЕЙС ----------------

root = tk.Tk()

root.title("Управление роботом")
root.geometry("750x650")
root.minsize(650, 550)

notebook = ttk.Notebook(root)
notebook.pack(
    fill="both",
    expand=True,
    padx=10,
    pady=10
)

servo_tab = ttk.Frame(notebook)
position_tab = ttk.Frame(notebook)

notebook.add(servo_tab, text="Оси / Серво")
notebook.add(position_tab, text="Позиции")


# Подключение Arduino
connection_frame = ttk.LabelFrame(
    servo_tab,
    text="Подключение Arduino"
)
connection_frame.pack(
    fill="x",
    padx=10,
    pady=10
)

port_box = ttk.Combobox(
    connection_frame,
    width=15,
    state="readonly"
)
port_box.pack(side="left", padx=5, pady=10)

ttk.Button(
    connection_frame,
    text="Обновить порты",
    command=refresh_ports
).pack(side="left", padx=5)

ttk.Button(
    connection_frame,
    text="Подключить",
    command=connect_arduino
).pack(side="left", padx=5)

status_label = ttk.Label(
    connection_frame,
    text="Нет подключения",
    foreground="red"
)
status_label.pack(side="left", padx=10)


# Настройка сервоприводов: оси 1-5 кнопки +/-
servo_frame = ttk.LabelFrame(
    servo_tab,
    text="Настройка углов (оси 1-5)"
)
servo_frame.pack(
    fill="both",
    expand=True,
    padx=10,
    pady=10
)

for i in range(GRIPPER_INDEX):
    frame = ttk.Frame(servo_frame)
    frame.pack(fill="x", padx=10, pady=8)

    ttk.Label(
        frame,
        text=f"Ось {i + 1}",
        width=12
    ).pack(side="left")

    ttk.Button(
        frame,
        text="−",
        width=4,
        command=lambda index=i: change_angle(index, -STEP)
    ).pack(side="left", padx=5)

    label = ttk.Label(
        frame,
        text=f"{angles[i]}°",
        width=6,
        font=("Arial", 12, "bold"),
        anchor="center"
    )
    label.pack(side="left", padx=10)

    ttk.Button(
        frame,
        text="+",
        width=4,
        command=lambda index=i: change_angle(index, STEP)
    ).pack(side="left", padx=5)

    angle_labels.append(label)


# Захват (6-я ось) — тумблер Открыто/Закрыто
gripper_frame = ttk.LabelFrame(
    servo_tab,
    text="Захват (ось 6)"
)
gripper_frame.pack(
    fill="x",
    padx=10,
    pady=10
)

gripper_var = tk.IntVar(value=1)  # 1 — открыт

# Стиль-обманка: в стандартном ttk нет настоящего тумблера,
# поэтому используем чекбокс с понятной подписью "Открыто/Закрыто"
try:
    style = ttk.Style()
    style.configure(
        "Switch.TCheckbutton",
        font=("Arial", 11, "bold"),
    )
except Exception:
    pass

gripper_switch = ttk.Checkbutton(
    gripper_frame,
    text="Открыто / Закрыто",
    style="Switch.TCheckbutton",
    variable=gripper_var,
    command=lambda: set_gripper("OPEN" if gripper_var.get() else "CLOSE"),
)

gripper_switch.pack(side="left", padx=10, pady=10)

gripper_label = ttk.Label(
    gripper_frame,
    text="ЗАХВАТ: ОТКРЫТ",
    foreground="green",
    font=("Arial", 11, "bold")
)
gripper_label.pack(side="left", padx=15)


ttk.Button(
    servo_tab,
    text="ПРИМЕНИТЬ ВСЕ УГЛЫ",
    command=apply_angles
).pack(pady=10)


# Вкладка позиций
main_position_frame = ttk.Frame(position_tab)
main_position_frame.pack(
    fill="both",
    expand=True,
    padx=15,
    pady=15
)

ttk.Label(
    main_position_frame,
    text="Список позиций",
    font=("Arial", 12, "bold")
).pack(pady=5)

position_list = tk.Listbox(
    main_position_frame,
    height=12,
    font=("Arial", 11)
)
position_list.pack(
    fill="both",
    expand=True,
    pady=5
)

position_list.bind(
    "<<ListboxSelect>>",
    select_position
)


# Кнопки позиций
position_buttons = ttk.Frame(main_position_frame)
position_buttons.pack(pady=10)

ttk.Button(
    position_buttons,
    text="СОХРАНИТЬ ПОЗИЦИЮ",
    command=add_position
).pack(side="left", padx=5)

ttk.Button(
    position_buttons,
    text="УДАЛИТЬ ПОЗИЦИЮ",
    command=delete_position
).pack(side="left", padx=5)


# Ручной переход
ttk.Button(
    main_position_frame,
    text="РУЧНОЙ ПЕРЕХОД",
    command=manual_transition
).pack(pady=8)


# Настройка интервала
interval_frame = ttk.LabelFrame(
    main_position_frame,
    text="Автоматический режим"
)
interval_frame.pack(
    fill="x",
    pady=10
)

ttk.Label(
    interval_frame,
    text="Интервал (секунды):"
).pack(side="left", padx=5, pady=10)

interval_entry = ttk.Entry(
    interval_frame,
    width=10
)
interval_entry.insert(0, "3")
interval_entry.pack(side="left", padx=5)


# Кнопки автоперехода
auto_buttons = ttk.Frame(main_position_frame)
auto_buttons.pack(pady=10)

ttk.Button(
    auto_buttons,
    text="АВТОПЕРЕХОД",
    command=start_auto
).pack(side="left", padx=5)

ttk.Button(
    auto_buttons,
    text="СТОП",
    command=stop_sequence
).pack(side="left", padx=5)


auto_status_label = ttk.Label(
    main_position_frame,
    text="Автопереход выключен",
    foreground="red"
)
auto_status_label.pack(pady=5)

current_position_label = ttk.Label(
    main_position_frame,
    text="Текущая позиция: нет"
)
current_position_label.pack(pady=5)


# Запуск
load_positions()
update_position_list()
refresh_ports()

root.protocol(
    "WM_DELETE_WINDOW",
    close_program
)

root.mainloop()
