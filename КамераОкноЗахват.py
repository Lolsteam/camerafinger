import cv2
import tkinter as tk
from PIL import Image, ImageTk
import mediapipe as mp
import numpy as np
import time
import threading

# --- Импорты для управления и голоса ---
try:
    from pynput.mouse import Button, Controller
    from pynput.keyboard import Controller as KeyboardController, Key
except ImportError:
    print("Ошибка: Не установлена библиотека pynput.")
    print("Выполните: pip install pynput")
    exit()

try:
    import speech_recognition as sr

    SPEECH_AVAILABLE = True
except ImportError:
    SPEECH_AVAILABLE = False
    print("Внимание: Библиотека SpeechRecognition не установлена. Голосовой ввод недоступен.")
    print("Выполните: pip install SpeechRecognition pyaudio")

import subprocess
import re


class SmartCamera:
    def __init__(self):
        # --- Инициализация GUI ---
        self.root = tk.Tk()
        self.root.title("Smart Camera")
        self.root.overrideredirect(True)

        self.width = 800
        self.height = 600
        self.min_width = 320
        self.min_height = 240

        self.root.geometry(f"{self.width}x{self.height}+100+100")
        self.root.attributes('-topmost', True)

        try:
            self.root.tk.call('::tk::unsupported::MacWindowStyle', 'style', self.root._w, 'help', 'none')
        except:
            pass
        try:
            self.root.attributes('-transparent', True)
            self.root.config(bg='systemTransparent')
        except:
            pass

        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height,
                                highlightthickness=0, bg='black')
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Переменные окна
        self.x = 0;
        self.y = 0
        self.resizing = False
        self.resize_corner = None
        self.corner_size = 20
        self.start_x = 0;
        self.start_y = 0
        self.start_width = 0;
        self.start_height = 0
        self.start_win_x = 0;
        self.start_win_y = 0

        # Бинды мыши
        self.canvas.bind('<Button-1>', self.on_click)
        self.canvas.bind('<B1-Motion>', self.on_drag)
        self.canvas.bind('<ButtonRelease-1>', self.on_release)
        self.canvas.bind('<Motion>', self.on_hover)
        self.canvas.bind('<Button-2>', lambda e: self.close())

        # Бинды клавиатуры
        self.root.bind('<Key-1>', self.set_mode_default)
        self.root.bind('<Key-2>', self.set_mode_hand_control)
        self.root.bind('<Escape>', lambda e: self.close())

        # --- БИНДЫ ЧУВСТВИТЕЛЬНОСТИ ---
        self.root.bind('<plus>', lambda e: self.change_sensitivity(1))
        self.root.bind('<equal>', lambda e: self.change_sensitivity(1))
        self.root.bind('<minus>', lambda e: self.change_sensitivity(-1))
        self.root.bind('<underscore>', lambda e: self.change_sensitivity(-1))
        self.root.bind('<KP_Add>', lambda e: self.change_sensitivity(1))
        self.root.bind('<KP_Subtract>', lambda e: self.change_sensitivity(-1))

        self.root.focus_force()

        # Камера
        self.cap = cv2.VideoCapture(0)
        if not self.cap.isOpened():
            self.root.destroy();
            return

        # MediaPipe
        self.mp_hands = mp.solutions.hands
        self.hands = self.mp_hands.Hands(
            model_complexity=0,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
            max_num_hands=1
        )

        self.screen_width = self.root.winfo_screenwidth()
        self.screen_height = self.root.winfo_screenheight()

        # --- Pynput & Speech ---
        self.mouse = Controller()
        if SPEECH_AVAILABLE:
            self.keyboard = KeyboardController()
            self.recognizer = sr.Recognizer()

        self.is_listening = False

        self.mode = 1
        self.hand_detected = False
        self.running = True

        # --- НАСТРОЙКИ ДВИЖЕНИЯ ---
        self.target_x = 0.0
        self.target_y = 0.0
        start_pos = self.mouse.position
        self.current_x = float(start_pos[0])
        self.current_y = float(start_pos[1])

        self.easing = 0.15  # Фиксированное сглаживание

        # --- ПАРАМЕТРЫ ЧУВСТВИТЕЛЬНОСТИ ---
        self.sensitivity_level = 0  # Уровень для отображения (0 = дефолт)
        self.sensitivity_factor = 1.0  # Множитель скорости (1.0 = дефолт)
        self.overlay_end_time = 0  # Таймер текста

        # Жесты
        self.pinch_trigger_ratio = 0.22
        self.pinch_release_ratio = 0.30

        self.is_index_pinched = False
        self.last_index_release_time = 0
        self.ignore_index_pinch = False
        self.is_middle_pinched = False

        # --- НОВОЕ: Стирание текста (большой + безымянный) ---
        self.is_ring_pinched = False
        self.backspace_repeat_delay = 0.1  # Задержка между повторениями (секунды)
        self.last_backspace_time = 0

        # --- НОВОЕ: Enter (большой + мизинец) ---
        self.is_pinky_pinched = False

        self.mouse_thread = threading.Thread(target=self.mouse_worker, daemon=True)
        self.mouse_thread.start()

        self.update_frame()

    # --- GUI Methods ---
    def set_mode_default(self, event=None):
        self.mode = 1
        self.hand_detected = False
        if self.is_index_pinched:
            self.mouse.release(Button.left)
            self.is_index_pinched = False

    def set_mode_hand_control(self, event=None):
        self.mode = 2
        pos = self.mouse.position
        self.current_x, self.current_y = pos[0], pos[1]
        self.target_x, self.target_y = pos[0], pos[1]

    # --- ИЗМЕНЕНИЕ ЧУВСТВИТЕЛЬНОСТИ (СКОРОСТИ) ---
    def change_sensitivity(self, delta):
        self.sensitivity_level += delta

        base = 1.0
        step = 0.15

        self.sensitivity_factor = base + (self.sensitivity_level * step)

        if self.sensitivity_factor < 0.1:
            self.sensitivity_factor = 0.1

        self.overlay_end_time = time.time() + 2.0
        print(f"Level: {self.sensitivity_level}, Factor: {self.sensitivity_factor:.2f}")

    def get_corner(self, x, y):
        w = self.canvas.winfo_width();
        h = self.canvas.winfo_height()
        if x <= self.corner_size and y <= self.corner_size:
            return 'nw'
        elif x >= w - self.corner_size and y <= self.corner_size:
            return 'ne'
        elif x <= self.corner_size and y >= h - self.corner_size:
            return 'sw'
        elif x >= w - self.corner_size and y >= h - self.corner_size:
            return 'se'
        return None

    def on_hover(self, event):
        corner = self.get_corner(event.x, event.y)
        self.canvas.config(cursor='crosshair' if corner else '')

    def on_click(self, event):
        self.root.focus_set()
        corner = self.get_corner(event.x, event.y)
        if corner:
            self.resizing = True;
            self.resize_corner = corner
            self.start_x = event.x_root;
            self.start_y = event.y_root
            self.start_width = self.canvas.winfo_width();
            self.start_height = self.canvas.winfo_height()
            self.start_win_x = self.root.winfo_x();
            self.start_win_y = self.root.winfo_y()
        else:
            self.x = event.x;
            self.y = event.y

    def on_drag(self, event):
        if self.resizing:
            dx = event.x_root - self.start_x;
            dy = event.y_root - self.start_y
            new_w, new_h = self.start_width, self.start_height
            new_x, new_y = self.start_win_x, self.start_win_y
            if self.resize_corner == 'se':
                new_w = max(320, self.start_width + dx);
                new_h = max(240, self.start_height + dy)
            elif self.resize_corner == 'sw':
                new_w = max(320, self.start_width - dx);
                new_h = max(240, self.start_height + dy)
                if new_w > 320: new_x = self.start_win_x + dx
            elif self.resize_corner == 'ne':
                new_w = max(320, self.start_width + dx);
                new_h = max(240, self.start_height - dy)
                if new_h > 240: new_y = self.start_win_y + dy
            elif self.resize_corner == 'nw':
                new_w = max(320, self.start_width - dx);
                new_h = max(240, self.start_height - dy)
                if new_w > 320: new_x = self.start_win_x + dx;
                if new_h > 240: new_y = self.start_win_y + dy
            self.width = int(new_w);
            self.height = int(new_h)
            self.root.geometry(f"{self.width}x{self.height}+{new_x}+{new_y}")
        else:
            x = self.root.winfo_x() + (event.x - self.x)
            y = self.root.winfo_y() + (event.y - self.y)
            self.root.geometry(f"+{x}+{y}")

    def on_release(self, event):
        self.resizing = False;
        self.resize_corner = None

    def calculate_distance(self, p1, p2):
        return np.sqrt((p1.x - p2.x) ** 2 + (p1.y - p2.y) ** 2)

    # --- VOICE WORKER ---
    def _voice_recognition_thread(self):
        if not SPEECH_AVAILABLE: return

        try:
            with sr.Microphone() as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=0.3)
                audio = self.recognizer.listen(source, timeout=8, phrase_time_limit=15)
                try:
                    text = self.recognizer.recognize_google(audio, language="ru-RU")
                    if text:
                        print(f"Распознано: {text}")

                        # Проверяем голосовые команды
                        if self._process_voice_command(text):
                            return  # Команда выполнена, не печатаем текст

                        # Если не команда, печатаем текст
                        self.keyboard.type(text + " ")
                except sr.UnknownValueError:
                    print("Речь не распознана")
                except sr.RequestError as e:
                    print(f"Ошибка сервиса: {e}")
        except Exception as e:
            print(f"Ошибка микрофона: {e}")
        finally:
            self.is_listening = False

    def _process_voice_command(self, text):
        """Обработка голосовых команд для открытия/закрытия/сворачивания приложений"""
        text_lower = text.lower()

        # Команда "открой"
        open_patterns = [r'открой\s+(.+)', r'запусти\s+(.+)', r'включи\s+(.+)']
        for pattern in open_patterns:
            match = re.search(pattern, text_lower)
            if match:
                app_name = match.group(1).strip()
                self._open_application(app_name)
                return True

        # Команда "закрой"
        close_patterns = [r'закрой\s+(.+)', r'выключи\s+(.+)', r'останови\s+(.+)']
        for pattern in close_patterns:
            match = re.search(pattern, text_lower)
            if match:
                app_name = match.group(1).strip()
                self._close_application(app_name)
                return True

        # Команда "сверни"
        minimize_patterns = [r'сверни\s+(.+)', r'сверь\s+(.+)', r'минимизируй\s+(.+)', r'скрой\s+(.+)']
        for pattern in minimize_patterns:
            match = re.search(pattern, text_lower)
            if match:
                app_name = match.group(1).strip()
                self._minimize_application(app_name)
                return True

        return False

    def _get_app_from_mapping(self, app_name_input):
        """Находит приложение по названию с нечетким соответствием"""
        app_mapping = {
            'рисовалку': 'Tayasui Sketches',
            'яндекс музыка': 'Yandex Music',
            'яндекс музыку': 'Yandex Music',
            'музыку': 'Yandex Music',
            'музыка': 'Yandex Music',
            'сафари': 'Safari',
            'хром': 'Google Chrome',
            'chrome': 'Google Chrome',
            'телеграм': 'Telegram',
            'телеграмм': 'Telegram',
            'spotify': 'Spotify',
            'спотифай': 'Spotify',
            'код': 'Visual Studio Code',
            'vscode': 'Visual Studio Code',
            'заметки': 'Notes',
            'календарь': 'Calendar',
            'почту': 'Mail',
            'finder': 'Finder',
            'финдер': 'Finder',
            'настройки': 'System Preferences',
            'системные настройки': 'System Settings',
            'терминал': 'Terminal',
            # Knife Hit - разные варианты
            'knife hit': 'Knife Hit',
            'knife': 'Knife Hit',
            'найф хит': 'Knife Hit',
            'найф': 'Knife Hit',
            # Geometry Dash - МНОГО вариантов для надежности
            'geometry dash': 'Geometry',
            'geometry': 'Geometry',
            'geomet': 'Geometry',
            'geom': 'Geometry',
            'геометри даш': 'Geometry',
            'геометри': 'Geometry',
            'геомет': 'Geometry',
            'джеометри даш': 'Geometry',
            'джеометри': 'Geometry',
            'джиометри': 'Geometry',
            'дж': 'Geometry',  # На случай если только это распознает
        }

        # Сначала точное совпадение
        app_name_lower = app_name_input.lower().strip()
        if app_name_lower in app_mapping:
            return app_mapping[app_name_lower]

        # Если не нашли точное совпадение, ищем частичное
        for key, value in app_mapping.items():
            if key in app_name_lower or app_name_lower in key:
                return value

        # Если ничего не нашли, возвращаем как есть
        return app_name_input

    def _open_application(self, app_name):
        """Открывает приложение на macOS и выводит его окна на передний план"""
        try:
            # Специальная обработка для YouTube
            if app_name.lower() in ['ютуб', 'youtube']:
                subprocess.run(['open', 'https://www.youtube.com'], check=True)
                print(f"✓ Открыт YouTube в браузере")
                return

            # Ищем приложение через новую функцию
            app_to_open = self._get_app_from_mapping(app_name)

            # Более надежный AppleScript с принудительным выводом окон
            script = f'''
            tell application "{app_to_open}"
                activate
                reopen
            end tell
            tell application "System Events"
                set frontmost of process "{app_to_open}" to true
            end tell
            '''

            subprocess.run(['osascript', '-e', script], check=True,
                           capture_output=True, text=True)
            print(f"✓ Открыто: {app_to_open}")

        except subprocess.CalledProcessError as e:
            print(f"✗ Не удалось открыть: {app_name}")
            print(f"Ошибка: {e.stderr if e.stderr else 'неизвестная'}")

            # Пробуем альтернативный метод через open с флагом для нового окна
            try:
                subprocess.run(['open', '-a', app_to_open], check=True)
                # Дополнительно пытаемся вывести на передний план
                time.sleep(0.3)  # Небольшая задержка
                script2 = f'tell application "System Events" to set frontmost of process "{app_to_open}" to true'
                subprocess.run(['osascript', '-e', script2], check=False)
                print(f"✓ Открыто (альтернативный метод): {app_to_open}")
            except Exception as e2:
                print(f"✗ Приложение не найдено: {app_name}")
                print(f"Ошибка: {e2}")

    def _minimize_application(self, app_name):
        """Сворачивает окна приложения на macOS"""
        try:
            app_to_minimize = self._get_app_from_mapping(app_name)

            # Сворачиваем все окна приложения через AppleScript
            script = f'''
            tell application "{app_to_minimize}"
                set miniaturized of every window to true
            end tell
            '''

            subprocess.run(['osascript', '-e', script], check=True,
                           capture_output=True, text=True)
            print(f"✓ Свернуто: {app_to_minimize}")

        except subprocess.CalledProcessError as e:
            # Пробуем альтернативный метод через System Events
            try:
                script2 = f'''
                tell application "System Events"
                    tell process "{app_to_minimize}"
                        set visible to false
                    end tell
                end tell
                '''
                subprocess.run(['osascript', '-e', script2], check=True)
                print(f"✓ Свернуто (альтернативный метод): {app_to_minimize}")
            except:
                print(f"✗ Не удалось свернуть: {app_name}")
                print(f"Ошибка: приложение не запущено или нет окон")
        except Exception as e:
            print(f"✗ Ошибка при сворачивании {app_name}: {e}")

    def _close_application(self, app_name):
        """Закрывает приложение на macOS"""
        try:
            app_to_close = self._get_app_from_mapping(app_name)

            # Закрываем приложение через AppleScript
            script = f'tell application "{app_to_close}" to quit'
            subprocess.run(['osascript', '-e', script], check=True)
            print(f"✓ Закрыто: {app_to_close}")

        except subprocess.CalledProcessError:
            print(f"✗ Не удалось закрыть: {app_name}")
        except Exception as e:
            print(f"✗ Ошибка при закрытии {app_name}: {e}")

    # --- MOUSE WORKER ---
    def mouse_worker(self):
        remainder_x = 0.0
        remainder_y = 0.0

        while self.running:
            if self.mode == 2 and self.hand_detected:
                try:
                    diff_x = self.target_x - self.current_x
                    diff_y = self.target_y - self.current_y

                    step_x = diff_x * self.easing
                    step_y = diff_y * self.easing

                    self.current_x += step_x
                    self.current_y += step_y
                    move_x_float = step_x + remainder_x
                    move_y_float = step_y + remainder_y
                    move_x_int = int(move_x_float)
                    move_y_int = int(move_y_float)
                    remainder_x = move_x_float - move_x_int
                    remainder_y = move_y_float - move_y_int
                    if move_x_int != 0 or move_y_int != 0:
                        self.mouse.move(move_x_int, move_y_int)
                except Exception:
                    pass
            time.sleep(0.005)

    def process_hand_logic(self, frame):
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results = self.hands.process(rgb_frame)
        h, w, _ = frame.shape

        if results.multi_hand_landmarks:
            self.hand_detected = True
            for hand_landmarks in results.multi_hand_landmarks:
                landmarks = hand_landmarks.landmark

                wrist = landmarks[0]
                thumb_tip = landmarks[4]
                index_mcp = landmarks[5]
                index_tip = landmarks[8]
                middle_mcp = landmarks[9]
                middle_tip = landmarks[12]
                ring_tip = landmarks[16]
                pinky_tip = landmarks[20]

                # --- Позиционирование (С УЧЕТОМ ЧУВСТВИТЕЛЬНОСТИ) ---
                palm_x_rel = (wrist.x + middle_mcp.x) / 2
                palm_y_rel = (wrist.y + middle_mcp.y) / 2

                palm_x_rel = 0.5 + (palm_x_rel - 0.5) * self.sensitivity_factor
                palm_y_rel = 0.5 + (palm_y_rel - 0.5) * self.sensitivity_factor

                palm_x_rel = max(0.0, min(palm_x_rel, 1.0))
                palm_y_rel = max(0.0, min(palm_y_rel, 1.0))

                raw_target_x = int(palm_x_rel * self.screen_width)
                raw_target_y = int(palm_y_rel * self.screen_height)
                self.target_x = max(1, min(raw_target_x, self.screen_width - 2))
                self.target_y = max(1, min(raw_target_y, self.screen_height - 2))

                # --- Размер ладони ---
                palm_size = self.calculate_distance(wrist, index_mcp)
                if palm_size < 0.01: palm_size = 0.01

                # --- ПРОВЕРКА НА КУЛАК ---
                fingers_folded_count = 0
                check_fingers = [index_tip, middle_tip, ring_tip, pinky_tip]

                for tip in check_fingers:
                    dist_to_wrist = self.calculate_distance(tip, wrist)
                    if dist_to_wrist < palm_size * 1.3:
                        fingers_folded_count += 1

                if fingers_folded_count == 4:
                    if SPEECH_AVAILABLE and not self.is_listening:
                        self.is_listening = True
                        threading.Thread(target=self._voice_recognition_thread, daemon=True).start()
                    return frame

                # --- Обычные жесты ---
                current_time = time.time()

                # Указательный палец (левый клик)
                index_dist = self.calculate_distance(thumb_tip, index_tip)
                index_rel = index_dist / palm_size

                if not self.is_index_pinched:
                    if index_rel < self.pinch_trigger_ratio:
                        self.is_index_pinched = True
                        self.mouse.press(Button.left)
                        self.ignore_index_pinch = False
                else:
                    if index_rel > self.pinch_release_ratio:
                        self.is_index_pinched = False
                        if not self.ignore_index_pinch:
                            self.mouse.release(Button.left)
                        self.last_index_release_time = current_time
                        self.ignore_index_pinch = False

                # Средний палец (правый клик)
                middle_dist = self.calculate_distance(thumb_tip, middle_tip)
                middle_rel = middle_dist / palm_size

                if not self.is_middle_pinched:
                    if middle_rel < self.pinch_trigger_ratio:
                        self.is_middle_pinched = True
                        self.mouse.click(Button.right)
                else:
                    if middle_rel > self.pinch_release_ratio:
                        self.is_middle_pinched = False

                # --- НОВОЕ: Безымянный палец (стирание текста) ---
                ring_dist = self.calculate_distance(thumb_tip, ring_tip)
                ring_rel = ring_dist / palm_size

                if not self.is_ring_pinched:
                    if ring_rel < self.pinch_trigger_ratio:
                        self.is_ring_pinched = True
                        # Первое нажатие Backspace
                        if SPEECH_AVAILABLE:
                            self.keyboard.press(Key.backspace)
                            self.keyboard.release(Key.backspace)
                            self.last_backspace_time = current_time
                else:
                    if ring_rel > self.pinch_release_ratio:
                        # Отпустили жест
                        self.is_ring_pinched = False
                    else:
                        # Удерживают жест - повторяем Backspace
                        if current_time - self.last_backspace_time >= self.backspace_repeat_delay:
                            if SPEECH_AVAILABLE:
                                self.keyboard.press(Key.backspace)
                                self.keyboard.release(Key.backspace)
                                self.last_backspace_time = current_time

                # --- НОВОЕ: Мизинец (Enter) ---
                pinky_dist = self.calculate_distance(thumb_tip, pinky_tip)
                pinky_rel = pinky_dist / palm_size

                if not self.is_pinky_pinched:
                    if pinky_rel < self.pinch_trigger_ratio:
                        self.is_pinky_pinched = True
                        # Нажатие Enter
                        if SPEECH_AVAILABLE:
                            self.keyboard.press(Key.enter)
                            self.keyboard.release(Key.enter)
                else:
                    if pinky_rel > self.pinch_release_ratio:
                        self.is_pinky_pinched = False

                # Визуализация
                cx, cy = int(palm_x_rel * w), int(palm_y_rel * h)

                # Средний палец (правый клик)
                if self.is_middle_pinched:
                    mx, my = int(middle_tip.x * w), int(middle_tip.y * h)
                    tx, ty = int(thumb_tip.x * w), int(thumb_tip.y * h)
                    cv2.line(frame, (mx, my), (tx, ty), (0, 255, 255), 3)
                    cv2.putText(frame, "R-CLICK", (cx + 20, cy + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)

                # Безымянный палец (стирание)
                if self.is_ring_pinched:
                    rx, ry = int(ring_tip.x * w), int(ring_tip.y * h)
                    tx, ty = int(thumb_tip.x * w), int(thumb_tip.y * h)
                    cv2.line(frame, (rx, ry), (tx, ty), (255, 165, 0), 3)
                    cv2.putText(frame, "BACKSPACE", (cx + 20, cy - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 165, 0), 2)

                # Мизинец (Enter)
                if self.is_pinky_pinched:
                    px, py = int(pinky_tip.x * w), int(pinky_tip.y * h)
                    tx, ty = int(thumb_tip.x * w), int(thumb_tip.y * h)
                    cv2.line(frame, (px, py), (tx, ty), (0, 255, 0), 3)
                    cv2.putText(frame, "ENTER", (cx + 20, cy + 40), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

                # Указательный палец (левый клик)
                if self.is_index_pinched:
                    if self.ignore_index_pinch:
                        cv2.circle(frame, (cx, cy), 12, (0, 255, 255), -1)
                    else:
                        cv2.circle(frame, (cx, cy), 12, (0, 0, 255), -1)
                        ix, iy = int(index_tip.x * w), int(index_tip.y * h)
                        tx, ty = int(thumb_tip.x * w), int(thumb_tip.y * h)
                        cv2.line(frame, (ix, iy), (tx, ty), (0, 0, 255), 3)

                if not self.is_index_pinched and not self.is_middle_pinched and not self.is_ring_pinched and not self.is_pinky_pinched:
                    real_hand_x = int(((wrist.x + middle_mcp.x) / 2) * w)
                    real_hand_y = int(((wrist.y + middle_mcp.y) / 2) * h)
                    cv2.circle(frame, (real_hand_x, real_hand_y), 8, (255, 0, 255), -1)
        else:
            self.hand_detected = False
            if self.is_index_pinched:
                if not self.ignore_index_pinch:
                    self.mouse.release(Button.left)
                self.is_index_pinched = False
                self.ignore_index_pinch = False
            self.is_middle_pinched = False
            self.is_ring_pinched = False
            self.is_pinky_pinched = False

        # --- ОТРИСОВКА УРОВНЯ ЧУВСТВИТЕЛЬНОСТИ ---
        if time.time() < self.overlay_end_time:
            text = f"{'+' if self.sensitivity_level > 0 else ''}{self.sensitivity_level}"
            cv2.putText(frame, text, (30, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 255, 0), 3)

        return frame

    def update_frame(self):
        ret, frame = self.cap.read()
        if ret:
            frame = cv2.flip(frame, 1)
            if self.mode == 2:
                frame = self.process_hand_logic(frame)
            else:
                self.hand_detected = False

            current_width = self.canvas.winfo_width()
            current_height = self.canvas.winfo_height()
            if current_width > 1 and current_height > 1:
                frame_resized = cv2.resize(frame, (current_width, current_height))
                frame_rgb = cv2.cvtColor(frame_resized, cv2.COLOR_BGR2RGB)
                img = Image.fromarray(frame_rgb)
                imgtk = ImageTk.PhotoImage(image=img)
                self.canvas.delete("all")
                self.canvas.create_image(0, 0, anchor=tk.NW, image=imgtk)
                self.canvas.imgtk = imgtk
        self.root.after(10, self.update_frame)

    def close(self):
        self.running = False
        if self.is_index_pinched:
            self.mouse.release(Button.left)
        self.cap.release()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    app = SmartCamera()
    app.run()