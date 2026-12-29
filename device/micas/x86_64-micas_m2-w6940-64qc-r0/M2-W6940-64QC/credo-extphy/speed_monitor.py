import redis
import time
import re
import subprocess
import shlex
import os

# Connect Redis
REDIS_HOST = 'localhost'
REDIS_PORT = 6379
REDIS_DB = 4
REDIS_PASSWORD = None

EXTPHY_PATH = '/usr/share/sonic/hwsku/credo-extphy/extphy'

WATCH_KEYS = {
    'PORT|Ethernet256': 1,
    'PORT|Ethernet257': 0
}
WATCH_FIELD = 'speed'
EXTPHY_DEFAULT_SPEED = '10000'
EXTPHY_SUPPORTED_SPEEDS = {'1000', '10000'}

def log_message(message):
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    print(f"[{timestamp}] {message}")

def execute_extphy_command(unit, port, command, value):
    cmd = f"{EXTPHY_PATH} send {unit} {port} {command} {value}"
    log_message(f"execute cli: {cmd}")
    try:
        result = subprocess.run(
            shlex.split(cmd),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30
        )
        if result.returncode == 0 and "Command sent to daemon:" in result.stdout:
            log_message("Command sent to extphy daemon")
            if result.stdout.strip():
                log_message(f"Output: {result.stdout.strip()}")
            return True
        else:
            log_message(f"extphy send not acknowledged, exit: {result.returncode}")
            if result.stderr.strip():
                log_message(f"Output: {result.stderr.strip()}")
            elif result.stdout.strip():
                log_message(f"Output: {result.stdout.strip()}")
            return False
    except subprocess.TimeoutExpired:
        log_message(f"fail: execute timeout(30 sec)")
        return False
    except Exception as e:
        log_message(f"fail: execute cmd fail: {type(e).__name__} - {e}")
        return False

def get_redis_password():
    try:
        cmd = f"redis-cli --raw -n {REDIS_DB} -p {REDIS_PORT} CONFIG GET requirepass"
        print(f"Get Redis password: {cmd}")
        result = subprocess.run(
            shlex.split(cmd),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        lines = result.stdout.splitlines()
        if len(lines) < 2 or lines[0] != "requirepass":
            print("Could not read Redis requirepass")
            return None
        return lines[1]
    except subprocess.CalledProcessError as e:
        print(f"Error：execute redis-cli fail(exite code {e.returncode})")
        print(f"cmd stderr: {e.stderr.strip()}")
        return None
    except Exception as e:
        print(f"Error：Auto Get Redis password error: {type(e).__name__} - {e}")
        return None

def get_redis_connection():
    global REDIS_PASSWORD
    if REDIS_PASSWORD is None:
        REDIS_PASSWORD = get_redis_password()
        if REDIS_PASSWORD is None:
            return None
    try:
        r = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=REDIS_DB,
            password=REDIS_PASSWORD,
            decode_responses=True,
            socket_timeout=5
        )
        r.ping()
        print("Redis connect success")
        return r
    except redis.AuthenticationError:
        print(f"Redis connect fail: Authentication error (password may be incorrect)")
        REDIS_PASSWORD = None
        return None
    except Exception as e:
        print(f"Redis connect fail: {type(e).__name__} - {e}")
        REDIS_PASSWORD = None
        return None

def get_current_speeds(r):
    try:
        speeds = {}
        for key in WATCH_KEYS:
            speed = r.hget(key, WATCH_FIELD)
            if speed is not None:
                speeds[key] = speed
        return speeds
    except Exception as e:
        print(f"Error：Get Redis Data fail: {type(e).__name__} - {e}")
        return None

def monitor_redis_speed():
    print("=== Satrting Redis Speed Monitor ===")
    r = get_redis_connection()
    if not r:
        print("Redis Connect Fail,Failed to start the program")
        return
    observed_speeds = dict.fromkeys(WATCH_KEYS, EXTPHY_DEFAULT_SPEED)
    pending_ports = set()
    print(f"init speed：{observed_speeds}")
    print("Starting Monitor Redis...(Ctrl+C to stop)")
    try:
        while True:
            time.sleep(1)
            new_speeds = get_current_speeds(r)
            if new_speeds is None:
                continue

            for key, new_speed in new_speeds.items():
                old_speed = observed_speeds[key]
                if new_speed != old_speed:
                    observed_speeds[key] = new_speed
                    if new_speed not in EXTPHY_SUPPORTED_SPEEDS:
                        pending_ports.discard(key)
                        log_message(f"Ignoring unsupported speed {new_speed} for {key}")
                        continue
                    pending_ports.add(key)
                    log_message(f"Checked Redis {key} Changed from {old_speed} -> {new_speed}")

                if key in pending_ports:
                    port_index = WATCH_KEYS[key]
                    if execute_extphy_command(0, port_index, "speed_set", f"speed={new_speed}"):
                        pending_ports.remove(key)
                    else:
                        log_message(f"Port {port_index} speed {new_speed} send not confirmed; will retry")


    except KeyboardInterrupt:
        print("\nManually stopped the program")
    except Exception as e:
        print(f"\nAn error occurred during the listening process: {type(e).__name__} - {e}")
    finally:
        print("=== program exit ===")

if __name__ == "__main__":
    monitor_redis_speed()
