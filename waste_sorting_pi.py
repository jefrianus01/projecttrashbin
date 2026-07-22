import os
import sys
import time
import signal
import numpy as np
import cv2
import serial
import onnxruntime as ort
from picamera2 import Picamera2

from tensorflow.keras.applications.efficientnet import preprocess_input

# Suppress ONNX Runtime GPU discovery warnings
os.environ["ORT_LOGGING_LEVEL"] = "3"

# Model paths and configurations
MODEL_PATH = os.path.join(os.path.dirname(__file__), 'models', 'best_model_EfficientNetB0_20260720_175329.onnx')
SERIAL_PORT = '/dev/ttyACM0'
BAUD_RATE = 9600
IMG_SIZE = 224
CONFIDENCE_THRESHOLD = 0.5

LABELS = {0: 'non_recyclable', 1: 'recyclable'}
SERVO_OPEN = b'OPEN\n'
SERVO_CLOSE = b'CLOSE\n'

session = None
ser = None
picam2 = None
running = True


def init_onnx():
    global session
    if not os.path.exists(MODEL_PATH):
        print(f'Model not found: {MODEL_PATH}')
        sys.exit(1)
    session = ort.InferenceSession(MODEL_PATH)
    print(f'ONNX model loaded: {MODEL_PATH}')


def init_serial():
    global ser
    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
        time.sleep(2)
        print(f'Serial connected: {SERIAL_PORT}')
    except serial.SerialException as e:
        print(f'Serial error: {e}')
        sys.exit(1)


def init_camera():
    global picam2
    try:
        picam2 = Picamera2()
        # Configure camera to output standard RGB format
        config = picam2.create_still_configuration(main={"format": "RGB888"})
        picam2.configure(config)
        picam2.start()
        time.sleep(1)  # Warmup delay for stable exposure/white balance
        print('Picamera2 initialized successfully.')
    except Exception as e:
        print(f'Picamera2 init error: {e}')
        sys.exit(1)


def capture_image():
    global picam2
    try:
        # Capture frame directly as a numpy array
        frame_rgb = picam2.capture_array()
        
        # Convert RGB format from Picamera2 to BGR for cv2 compatibility
        frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
        
        # Optional: Uncomment the line below if your camera is mounted upside down
        # frame_bgr = cv2.rotate(frame_bgr, cv2.ROTATE_180)
        
        return frame_bgr
    except Exception as e:
        print(f'Failed to capture frame: {e}')
        return None


def preprocess(frame):
    # Input frame is in BGR format from capture_image()
    img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = cv2.resize(img, (IMG_SIZE, IMG_SIZE))
    img = img.astype(np.float32)
    img = preprocess_input(img)
    img = np.expand_dims(img, axis=0)
    return img


def predict(img):
    input_name = session.get_inputs()[0].name
    output_name = session.get_outputs()[0].name
    outputs = session.run([output_name], {input_name: img})
    prob = outputs[0][0][0]
    label_id = 1 if prob >= CONFIDENCE_THRESHOLD else 0
    return label_id, prob


def send_servo(command):
    if ser and ser.is_open:
        ser.write(command)
        print(f'Sent: {command.strip().decode()}')


def signal_handler(sig, frame):
    global running
    print('\nShutting down...')
    running = False


def main():
    global running, picam2, ser
    signal.signal(signal.SIGINT, signal_handler)

    print('=== Waste Sorting AI ===')
    init_onnx()
    init_serial()
    init_camera()

    send_servo(SERVO_CLOSE)
    print('Waiting for hand detection from Arduino...')

    while running:
        if ser and ser.in_waiting:
            line = ser.readline().decode().strip()
            if line == 'HAND_DETECTED':
                print('\nHand detected! Waiting for object to settle...')
                
                # Delay (1.5s) to allow hand to move away before taking photo
                time.sleep(1.5)
                
                frame = capture_image()
                if frame is None:
                    continue

                # Save the last captured frame for inspection/debugging
                cv2.imwrite('capture_last.jpg', frame)
                print('Image captured.')

                img = preprocess(frame)
                label_id, prob = predict(img)
                label = LABELS[label_id]
                confidence = prob if label_id == 1 else 1 - prob

                print(f'Prediction: {label} ({confidence:.2%})')

                if label_id == 1:
                    print('Recyclable -> Opening bin')
                    send_servo(SERVO_OPEN)
                    time.sleep(5)
                    send_servo(SERVO_CLOSE)
                else:
                    print('Non-recyclable -> Bin stays closed')
                    send_servo(SERVO_CLOSE)

                print('Waiting for next detection...')

        time.sleep(0.05)

    # Clean up resources on exit (Ctrl + C)
    if picam2:
        picam2.stop()
        print('Camera stopped.')
    if ser and ser.is_open:
        ser.close()
        print('Serial connection closed.')
    print('Done.')


if __name__ == '__main__':
    main()
