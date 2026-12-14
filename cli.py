"""
KestrelWOL - Command Line Interface & Background Daemon (cli.py)
Automated and headless machine wake utility with safety compliance (Anti-inrush delay & audit logging).
"""

import argparse
from pathlib import Path
import signal
import sys
import threading
from typing import Any, Dict, List, Optional
from services import AuditService, MonitorService, SchedulerService, StorageService, SystemService, WolDiagnosticService, WolService, WolSnifferService

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def wake_machines(
    machines_list: Optional[List[Dict[str, Any]]] = None,
    target_zone: Optional[str] = None,
    staggered_delay: float = 0.25,
    interface_ip: Optional[str] = None,
) -> None:
    """
    Despierta los equipos registrados aplicando las directivas de seguridad:
    - Escalonamiento anti-inrush current (250 ms por defecto).
    - Trazabilidad y auditoría forense NIS 2 / ENS.
    """
    storage = StorageService()
    audit = AuditService()
    chosen_iface = interface_ip if interface_ip is not None else storage.get_preferred_interface()
    wol = WolService(audit_service=audit, default_interface_ip=chosen_iface)

    if machines_list is None:
        machines_list = storage.load_machines()

    if not machines_list:
        print("[!] No hay equipos configurados en machines.json.")
        return

    # Filtrar por zona si se especificó
    if target_zone:
        zone_lower = target_zone.strip().lower()
        machines_list = [
            m for m in machines_list
            if (m.get("zone") or "General").strip().lower() == zone_lower
        ]
        if not machines_list:
            print(f"[!] No se encontraron equipos en la zona '{target_zone}'.")
            return

    print(f"[*] Iniciando proceso de arranque para {len(machines_list)} equipo(s)...")
    sent_count = wol.wake_all_sync(machines_list, staggered_delay=staggered_delay)
    print(f"[+] Paquetes mágicos transmitidos: {sent_count}")


def list_machines() -> None:
    """Muestra el inventario de equipos configurados en terminal."""
    storage = StorageService()
    machines = storage.load_machines()
    if not machines:
        print("[i] No hay equipos registrados en machines.json.")
        return

    print(f"\n{'NOMBRE':<22} {'IP':<16} {'MAC':<18} {'ZONA':<14} {'APAGADO':<12}")
    print("-" * 86)
    for m in machines:
        name = m.get("name", "N/A")
        ip = m.get("ip", "N/A")
        mac = m.get("mac", "N/A")
        zone = m.get("zone", "General")
        method = m.get("shutdown_method", "rpc")
        print(f"{name:<22} {ip:<16} {mac:<18} {zone:<14} {method:<12}")
    print()


def list_interfaces() -> None:
    """Muestra las interfaces de red IPv4 detectadas indicando si son físicas o virtuales."""
    interfaces = SystemService.get_network_interfaces()
    if not interfaces:
        print("[i] No se detectaron interfaces IPv4 activas.")
        return

    print(f"\n{'IP LOCAL':<16} {'TIPO':<9} {'SUBRED':<18} {'ADAPTADOR'}")
    print("-" * 76)
    for nic in interfaces:
        kind = "Virtual" if nic.get("is_virtual") else "Física"
        print(f"{nic.get('ip', ''):<16} {kind:<9} {nic.get('network', ''):<18} {nic.get('name', '')}")
    print()


def run_daemon(reload_interval: float = 30.0, interface_ip: Optional[str] = None) -> None:
    """
    Ejecuta el motor de horarios (SchedulerService) y monitorización (MonitorService)
    de forma desatendida sin interfaz gráfica ni sesión de usuario abierta.
    """
    SystemService.cleanup_stale_locks()
    daemon_lock = SystemService.acquire_daemon_lock()
    if daemon_lock is None:
        if sys.stdout is not None:
            print("[!] Ya existe una instancia de KestrelWOL --daemon ejecutándose en este equipo.", flush=True)
        return

    storage = StorageService()
    audit = AuditService()
    chosen_iface = interface_ip if interface_ip is not None else storage.get_preferred_interface()
    wol = WolService(audit_service=audit, default_interface_ip=chosen_iface)
    stop_event = threading.Event()

    def _on_watchdog_wake(machine: Dict[str, Any], _attempt: int, _max_retries: int) -> None:
        ok, _ = wol.wake_single(machine)
        if ok:
            monitor.track_power_transition(machine, expected_status="online")

    monitor = MonitorService(audit_service=audit, on_watchdog_wake=_on_watchdog_wake)

    def _on_scheduled_wake(machine: Dict[str, Any]) -> None:
        ok, _ = wol.wake_single(machine)
        if ok:
            monitor.track_power_transition(machine, expected_status="online")

    scheduler = SchedulerService(
        on_trigger_wake=_on_scheduled_wake,
        audit_service=audit,
    )

    def _handle_signal(_signum, _frame) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except Exception:
            pass

    machines = storage.load_machines()
    monitor.set_machines(machines)
    scheduler.set_machines(machines)
    monitor.start()
    scheduler.start()

    audit.log("DAEMON_START", status="SUCCESS", details=f"Modo --daemon activo ({len(machines)} equipos)")
    if sys.stdout is not None:
        print(f"[OK] KestrelWOL Daemon iniciado ({len(machines)} equipos monitorizados). Ctrl+C para detener.", flush=True)

    try:
        while not stop_event.wait(timeout=reload_interval):
            latest = storage.load_machines()
            monitor.set_machines(latest)
            scheduler.set_machines(latest)
    finally:
        scheduler.stop()
        monitor.stop()
        audit.log("DAEMON_STOP", status="SUCCESS", details="Modo --daemon detenido limpiamente")
        SystemService.release_daemon_lock(daemon_lock)


def main():
    parser = argparse.ArgumentParser(
        prog="kestrelwol",
        description="KestrelWOL - Herramienta CLI/Daemon de encendido remoto seguro y telemetría de red"
    )
    parser.add_argument("--all", action="store_true", help="Enciende todos los equipos activos registrados")
    parser.add_argument("--zone", type=str, default=None, help="Filtra y enciende únicamente una zona específica")
    parser.add_argument("--delay", type=float, default=0.25, help="Retardo en segundos entre envíos UDP (defecto: 0.25s)")
    parser.add_argument("--list", action="store_true", help="Lista todos los equipos configurados")
    parser.add_argument("--import-csv", type=str, default=None, help="Ruta a un archivo CSV para importar equipos")
    parser.add_argument("--export-csv", type=str, default=None, help="Ruta de destino para exportar inventario a CSV")
    parser.add_argument("--check-services", type=str, default=None, help="Comprueba puertos RDP, SSH, WEB, VNC en una IP")
    parser.add_argument("--shutdown", type=str, default=None, help="Ordena apagado remoto a la IP especificada")
    parser.add_argument("--reboot", type=str, default=None, help="Ordena reinicio remoto a la IP especificada")
    parser.add_argument("--suspend", type=str, default=None, help="Ordena suspensión remota (Sleep) a la IP especificada")
    parser.add_argument("--hibernate", type=str, default=None, help="Ordena hibernación remota a la IP especificada")
    parser.add_argument("--method", type=str, default="rpc", choices=["rpc", "ssh_linux", "ssh_windows"], help="Método para --shutdown/--reboot/--suspend/--hibernate (defecto: rpc)")
    parser.add_argument("--ssh-user", type=str, default=None, help="Usuario SSH opcional para --shutdown/--reboot")
    parser.add_argument("--ssh-key", type=str, default=None, help="Ruta a llave privada SSH para --shutdown/--reboot")
    parser.add_argument("--daemon", action="store_true", help="Ejecuta horarios y monitorización en segundo plano sin GUI")
    parser.add_argument("--install-service", action="store_true", help="Instala el daemon al arranque de Windows (NSSM o Tarea SYSTEM)")
    parser.add_argument("--uninstall-service", action="store_true", help="Desinstala el servicio/tarea de fondo de Windows")
    parser.add_argument("--service-status", action="store_true", help="Muestra el estado del servicio/daemon de Windows")
    parser.add_argument("--verify-audit", action="store_true", help="Verifica la cadena criptográfica SHA-256 de audit.log")
    parser.add_argument("--wake-mac", type=str, default=None, help="Envía un Magic Packet directo a una MAC sin registro previo")
    parser.add_argument("--ip", type=str, default=None, help="IP opcional asociada a --wake-mac para broadcast dirigido")
    parser.add_argument("--subnet-mask", type=str, default=None, help="Máscara/CIDR opcional para --wake-mac (ej. /23)")
    parser.add_argument("--broadcast-target", type=str, default=None, help="IP de broadcast remota/VPN o dominio DDNS para --wake-mac (ej. 192.168.2.255)")
    parser.add_argument("--wol-port", type=int, default=None, help="Puerto UDP opcional para --wake-mac (defecto: 9 y 7)")
    parser.add_argument("--interface", type=str, default=None, help="IP local de la NIC de salida para enlazar sockets WoL (o 'auto')")
    parser.add_argument("--list-interfaces", action="store_true", help="Lista las interfaces IPv4 locales detectadas (físicas y virtuales)")
    parser.add_argument("--diagnose-wol", action="store_true", help="Diagnostica Fast Startup, Wake on Magic Packet y EEE en este PC Windows")
    parser.add_argument("--export-wol-script", type=str, default=None, help="Genera el script .ps1 (1 clic) para preparar un PC destino Windows para WoL")
    parser.add_argument("--sniff-wol", action="store_true", help="Escucha Magic Packets WoL en puertos UDP 7 y 9 hasta Ctrl+C")
    parser.add_argument("--pin", type=str, default=None, help="PIN de administrador requerido para acciones destructivas si el Modo Kiosco está activo")

    args = parser.parse_args()
    storage = StorageService()
    effective_iface = args.interface if args.interface is not None else storage.get_preferred_interface()

    # Coherencia de Modo Kiosco en CLI: bloquear acciones destructivas/admin sin PIN válido
    destructive_cli = any([
        args.shutdown,
        args.reboot,
        args.suspend,
        args.hibernate,
        args.import_csv,
        args.export_csv,
        args.install_service,
        args.uninstall_service,
    ])
    if destructive_cli and storage.is_kiosk_mode_enabled():
        remaining = storage.get_kiosk_lockout_remaining()
        if remaining > 0:
            AuditService().log(
                "KIOSK_UNLOCK_FAILED",
                status="WARNING",
                details=f"CLI bloqueada por enfriamiento anti-fuerza bruta ({remaining}s)",
            )
            print(f"[!] Demasiados intentos fallidos. Espera {remaining}s antes de volver a intentarlo.")
            sys.exit(1)
        if not args.pin:
            AuditService().log(
                "KIOSK_UNLOCK_FAILED",
                status="WARNING",
                details="Acción CLI destructiva/admin bloqueada por Modo Kiosco (falta --pin)",
            )
            print("[!] Modo Kiosco activo: acción bloqueada. Proporciona --pin <PIN> válido.")
            sys.exit(1)
        ok_pin, attempts, lockout = storage.verify_kiosk_pin_with_backoff(args.pin)
        if not ok_pin:
            extra = f" — bloqueo {lockout}s" if lockout > 0 else ""
            AuditService().log(
                "KIOSK_UNLOCK_FAILED",
                status="WARNING",
                details=f"PIN inválido en CLI (intento #{attempts}{extra})",
            )
            if lockout > 0:
                print(f"[!] PIN inválido (intento #{attempts}). Enfriamiento activado: {lockout}s.")
            else:
                print("[!] Modo Kiosco activo: acción bloqueada. Proporciona --pin <PIN> válido.")
            sys.exit(1)

    if args.daemon:
        run_daemon(interface_ip=effective_iface)
    elif args.list_interfaces:
        list_interfaces()
    elif args.diagnose_wol:
        report = WolDiagnosticService.diagnose_local_pc()
        print(f"\n[*] {report['summary']}\n")
        for item in report["checks"]:
            tag = item["status"].upper()
            print(f"  [{tag:<7}] {item['title']} -> {item['value']}")
            print(f"            {item['detail']}")
        print()
        sys.exit(0 if report["overall"] != "error" else 1)
    elif args.export_wol_script:
        ok, msg = WolDiagnosticService.export_target_setup_script(Path(args.export_wol_script), create_bat_launcher=True)
        print(f"[{'+' if ok else '!'}] {msg}")
        sys.exit(0 if ok else 1)
    elif args.sniff_wol:
        sniffer = WolSnifferService()
        ok, msg = sniffer.start(
            on_packet=lambda ev: print(
                f"[{ev['timestamp']}] UDP:{ev['port']} | {ev['source_ip']}:{ev['source_port']} -> "
                f"MAC {ev['target_mac']} ({ev['length']}B) [{'OK' if ev['is_valid_wol'] else 'NO-WOL'}]",
                flush=True,
            )
        )
        print(f"[{'+' if ok else '!'}] {msg}", flush=True)
        if not ok:
            sys.exit(1)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            sniffer.stop()
        sys.exit(0)
    elif args.verify_audit:
        res = AuditService.verify_integrity()
        print(f"[{'+' if res['valid'] else '!'}] {res['message']}")
        sys.exit(0 if res["valid"] else 1)
    elif args.wake_mac:
        audit = AuditService()
        wol = WolService(audit_service=audit, default_interface_ip=effective_iface)
        ok, msg = wol.send_packet(
            mac=args.wake_mac,
            ip=args.ip,
            host_name="CLI-Direct",
            subnet_mask=args.subnet_mask,
            interface_ip=args.interface,
            broadcast_target=args.broadcast_target,
            wol_port=args.wol_port,
        )
        print(f"[{'+' if ok else '!'}] {msg}")
        sys.exit(0 if ok else 1)
    elif args.install_service:
        ok, msg = SystemService.install_background_service()
        print(f"[{'+' if ok else '!'}] {msg}")
        sys.exit(0 if ok else 1)
    elif args.uninstall_service:
        ok, msg = SystemService.uninstall_background_service()
        print(f"[{'+' if ok else '!'}] {msg}")
        sys.exit(0 if ok else 1)
    elif args.service_status:
        print(SystemService.get_background_service_status())
    elif args.list:
        list_machines()
    elif args.import_csv:
        path = Path(args.import_csv)
        added, updated, msg = storage.import_machines_from_csv(path)
        print(f"[*] {msg}")
    elif args.export_csv:
        path = Path(args.export_csv)
        ok, msg = storage.export_machines_to_csv(path)
        print(f"[{'+' if ok else '!'}] {msg}")
    elif args.check_services:
        ip = args.check_services
        print(f"[*] Escaneando servicios estándar en {ip}...")
        res = SystemService.check_machine_services(ip)
        for srv, is_up in res.items():
            state = "ACTIVO" if is_up else "CERRADO"
            print(f"  [{state}] {srv.upper()}")
    elif args.shutdown:
        ip = args.shutdown
        print(f"[*] Solicitando apagado remoto ({args.method}) para {ip}...")
        ok, msg = SystemService.remote_power_action(
            ip, action="shutdown", method=args.method, ssh_user=args.ssh_user, ssh_key=args.ssh_key
        )
        print(f"[{'+' if ok else '!'}] {msg}")
    elif args.reboot:
        ip = args.reboot
        print(f"[*] Solicitando reinicio remoto ({args.method}) para {ip}...")
        ok, msg = SystemService.remote_power_action(
            ip, action="reboot", method=args.method, ssh_user=args.ssh_user, ssh_key=args.ssh_key
        )
        print(f"[{'+' if ok else '!'}] {msg}")
    elif args.suspend:
        ip = args.suspend
        print(f"[*] Solicitando suspensión remota ({args.method}) para {ip}...")
        ok, msg = SystemService.remote_power_action(
            ip, action="suspend", method=args.method, ssh_user=args.ssh_user, ssh_key=args.ssh_key
        )
        print(f"[{'+' if ok else '!'}] {msg}")
    elif args.hibernate:
        ip = args.hibernate
        print(f"[*] Solicitando hibernación remota ({args.method}) para {ip}...")
        ok, msg = SystemService.remote_power_action(
            ip, action="hibernate", method=args.method, ssh_user=args.ssh_user, ssh_key=args.ssh_key
        )
        print(f"[{'+' if ok else '!'}] {msg}")
    elif args.zone:
        wake_machines(target_zone=args.zone, staggered_delay=args.delay, interface_ip=effective_iface)
    else:
        wake_machines(staggered_delay=args.delay, interface_ip=effective_iface)


if __name__ == "__main__":
    main()
