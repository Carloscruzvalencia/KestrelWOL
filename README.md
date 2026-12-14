<div align="center">

<img src="assets/logo-banner.png" alt="KestrelWOL Banner" width="260" />

# KestrelWOL
### Industrial Remote Power, Network Fleet Management & Subnet Automation

[![Python](assets/badges/python.svg)](https://www.python.org/)
[![Windows](assets/badges/windows.svg)](https://microsoft.com)
[![CPU](assets/badges/cpu.svg)](#)
[![Protocol](assets/badges/protocol.svg)](#)
[![Audit](assets/badges/audit.svg)](#)
[![License](assets/badges/license.svg)](LICENSE)
[![Cost](assets/badges/cost.svg)](LICENSE)

<br/>

> **KestrelWOL** es una plataforma moderna, industrial y estricta para el control de energía remoto, encendido masivo programado (Wake-on-LAN) y telemetría de flotas informáticas en redes corporativas sin conexión a Internet (*Air-Gapped / Offline-First*).

</div>

---

## 📊 Comparativa de Características (Features)

| Funcionalidad / Aspecto Clave | 🦅 KestrelWOL | ◽ Otras herramientas WOL genéricas |
| :--- | :---: | :---: |
| **Protección eléctrica escalonada (anti inrush-current 250ms)** | ✔️ | ❌ |
| **Auditoría forense inmutable con SHA-256 encadenado** | ✔️ | ❌ |
| **Acceso directo en 1-clic a RDP (`mstsc`) y consola SSH** | ✔️ | ❌ |
| **Apagado y reinicio remoto controlado con aviso (30s)** | ✔️ | ❌ |
| **Programador semanal desatendido con System Tray** | ✔️ | 〰️ |
| **Agrupación y filtrado inteligente por zonas** | ✔️ | ❌ |
| **Importación/Exportación CSV segura (anti-fórmulas)** | ✔️ | ❌ |
| **Verificador de «Salud WoL» pre-apagado (`WoL READY` / `WoL BLOQUEADO`)** | ✔️ | ❌ |
| **Modo Kiosco / Solo Lectura con PIN (GUI + Bandeja + CLI + solo lectura)** | ✔️ | ❌ |
| **Script Zero-Touch `setup_wol_client.ps1` (Fast Startup, NIC física, Firewall, CSV/JSON)** | ✔️ | ❌ |
| **Sniffer UDP 7/9, VPN Directed Broadcast/DDNS, Watchdog y Secuencias de arranque** | ✔️ | ❌ |
| **Suspensión / Hibernación remota + detección de cambio de MAC en ARP (1 clic)** | ✔️ | ❌ |

---

## 💻 Instalación y Uso Rápido

### Requisitos del Sistema
- **Sistema Operativo**: Windows 10, Windows 11 o Windows Server (x64 / ARM64).
- **Entorno de Ejecución**: Python 3.10 o superior (el lanzador lo instala automáticamente si falta).

### 🚀 Lanzamiento en 1 Clic (Recomendado)
Haz doble clic en **`packaging/gui.pyw`** (sin ventana de terminal) o en **`run.bat`** para iniciar la aplicación al instante; las comprobaciones de entorno y permisos se ejecutan en segundo plano.

```cmd
# Lanzamiento directo desde CMD o PowerShell:
run.bat
```

### 📦 Ejecución Manual
```bash
# 1. Clonar o descargar el repositorio
cd WakeOnLanResetXr-main

# 2. Instalar dependencias en el entorno
pip install -r requirements.txt

# 3. Iniciar la aplicación
python main.py
```

> **Consejo para entornos sin consola**: Puedes iniciar el lanzador silencioso de Windows haciendo doble clic en **`packaging/gui.pyw`** para ocultar cualquier ventana de terminal en segundo plano.

---

## ⌨️ Utilidad de Línea de Comandos (CLI Headless)

KestrelWOL incluye una CLI desacoplada ideal para scripts de mantenimiento programado en el Programador de Tareas de Windows (*Task Scheduler*):

```bash
# Encender todos los equipos registrados con protección anti-inrush
python cli.py --all

# Encender únicamente los puestos pertenecientes a una sala o zona
python cli.py --zone "Oficina A"

# Ajustar el retardo eléctrico escalonado (ejemplo: 0.5 segundos)
python cli.py --all --delay 0.50

# Listar el inventario de dispositivos en terminal
python cli.py --list

# Escanear puertos y servicios abiertos en un host (RDP, SSH, WEB, VNC)
python cli.py --check-services <IP_EQUIPO>

# Ordenar un apagado, reinicio, suspensión o hibernación remota
python cli.py --shutdown <IP_EQUIPO>
python cli.py --reboot <IP_EQUIPO>
python cli.py --suspend <IP_EQUIPO>
python cli.py --hibernate <IP_EQUIPO>

# Diagnosticar este PC, exportar script Zero-Touch (.ps1) o abrir Sniffer UDP 7/9
python cli.py --diagnose-wol
python cli.py --export-wol-script "setup_wol_client.ps1"
python cli.py --sniff-wol

# Encender un equipo puntual (con soporte VPN / broadcast remoto o DDNS)
python cli.py --wake-mac AA:BB:CC:DD:EE:FF --ip 192.168.2.50 --broadcast-target 192.168.2.255 --wol-port 9

# Si el Modo Kiosco está activo, las acciones destructivas/admin requieren --pin
python cli.py --shutdown <IP_EQUIPO> --pin <TU_PIN>

# Listar interfaces de red (NICs físicas/virtuales) y forzar interfaz de salida WoL
python cli.py --list-interfaces
python cli.py --all --interface 192.168.1.10

# Verificar integridad criptográfica SHA-256 de audit.log
python cli.py --verify-audit

# Exportar o importar masivamente la base de datos a CSV
python cli.py --export-csv "inventario.csv"
python cli.py --import-csv "inventario.csv"
```

---

## 📦 Empaquetado Portable (`--onedir`) y Verificación SHA-256

Para evitar falsos positivos heurísticos de Windows Defender / SmartScreen habituales en binarios `--onefile` con descompresión en `%TEMP%`, **KestrelWOL** se compila en modo **`--onedir` sin UPX** mediante [KestrelWOL.spec](packaging/KestrelWOL.spec) y [build_release.py](packaging/build_release.py):

```bash
pip install pyinstaller
python packaging/build_release.py
```

El proceso genera:
- `dist/KestrelWOL-v1.1.0-win64-onedir.zip` (carpeta portable `KestrelWOL/` con `KestrelWOL.exe` y sus DLLs sin auto-extracción temporal).
- `dist/SHA256SUMS.txt` con las huellas SHA-256 verificables antes de ejecutar:

```powershell
Get-FileHash .\dist\KestrelWOL-v1.1.0-win64-onedir.zip -Algorithm SHA256
Get-FileHash .\dist\KestrelWOL\KestrelWOL.exe -Algorithm SHA256
```

---

## 🧪 Pruebas y Verificación del Sistema (Test Suite)

Para que desarrolladores y administradores puedan validar de forma instantánea la integridad de la aplicación y sus componentes sin dependencias adicionales:

```bash
# Ejecutar la suite completa con reporte formateado (< 1 segundo)
python tests/run_tests.py

# O mediante el descubridor estándar de Python:
python -m unittest discover tests
```

### Componentes Verificados en la Suite:
- **Red y WOL (`test_wol_service.py`)**: Sanitización regex de IPv4 y MAC, generación exacta del Magic Packet (102 bytes) y emisión UDP.
- **Auditoría Forense (`test_audit_service.py`)**: Encadenamiento criptográfico SHA-256 (*hash chaining*) y consistencia anti-manipulación.
- **Almacenamiento y CSV (`test_storage_service.py`)**: Normalización canónica de zonas y neutralización de inyecciones de fórmulas CSV (CWE-1236).
- **Programador Horario (`test_scheduler_service.py`)**: Coincidencia de horas/días semanales y prevención de disparos duplicados.
- **Detección de Sistema (`test_system_service.py`)**: Lectura de tabla ARP, filtrado de broadcasts/multicasts y exclusión de hosts ignorados.
- **Diagnóstico WoL, Kiosco, Sniffer, Watchdog y Secuencias (`test_wol_diagnostic_service.py`, `test_advanced_wol_features.py`)**: Manipulación de cadena SHA-256, bloqueo/desbloqueo Modo Kiosco con PIN, OUI offline + cambio de MAC en ARP, lock de daemon GUI/servicio y filtrado de adaptadores virtuales en `setup_wol_client.ps1`.

---

## 🛡️ Flujo Recomendado en Salas: Modo Kiosco + Verificador `WoL READY`

1. **Preparación Zero-Touch:** desde **Diagnosticar / Preparar PC → Generar `setup_wol_client.ps1`** (junto con su `.bat` de doble clic) en cada PC nuevo se desactiva Fast Startup, se activa WoL únicamente en adaptadores Ethernet físicos (ignorando Hyper-V, VMware, VirtualBox, TAP-Windows y Bluetooth), se abren las reglas mínimas de Firewall (ICMP Ping, TCP 3389/22) y se imprime el CSV/JSON listo para importar.
2. **Verificación pre-apagado (`WoL READY`):** mientras los puestos están `ONLINE`, KestrelWOL consulta su salud WoL por SSH/WinRM y muestra **`WoL READY`** (verde) o **`WoL BLOQUEADO`** (ámbar) antes de apagarlos.
3. **Operación diaria en Modo Kiosco (PIN):** activa **Kiosco** en la cabecera con un PIN (hash SHA-256). El operario o recepcionista solo ve el estado y los botones de encendido, ocultando Apagar/Reiniciar/RDP/SSH/IPs/MACs, marcando `machines.json` en solo lectura, exigiendo `--pin` en CLI destructiva, minimizando a bandeja al pulsar `X` y exigiendo PIN para salir desde la bandeja.
4. **Sincronización GUI + Servicio (`--daemon`):** si el servicio en segundo plano está activo, la GUI actúa como cliente visual (sin duplicar el Programador ni el Watchdog) y serializa `machines.json` y `audit.log` mediante lock entre procesos.

---

## 💬 Contacto

Para consultas generales, propuestas de mejora o reportes de seguridad relacionados con **KestrelWOL**, puedes comunicarte directamente a través de:

- **Consultas generales y soporte**: [a2carcruzinfo@gmail.com](mailto:a2carcruzinfo@gmail.com)
- **Reportes de vulnerabilidades y seguridad**: [a2carcruzinfo@gmail.com](mailto:a2carcruzinfo@gmail.com)

---

## 📜 Licencia y Atribución

Este proyecto es software libre y de código abierto bajo los términos de la **Licencia MIT**. Puedes consultar el texto íntegro en el archivo [LICENSE](LICENSE).

> **Aviso**: Cualquier redistribución o uso de este código debe preservar el aviso de copyright original y la atribución a los autores del proyecto.
