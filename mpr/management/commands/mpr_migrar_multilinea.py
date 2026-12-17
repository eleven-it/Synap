# -*- coding: utf-8 -*-
"""
Migración MPR multi-línea en un solo comando (PR #108).

Simulación (default, solo lectura):
    python manage.py mpr_migrar_multilinea administranet92

Aplicar (con carga móvil y aprobación de partes pausadas):
    python manage.py mpr_migrar_multilinea administranet92 --apply --confirmo-ventana \
        --backup-dir /backups/mpr

Lógica: mpr.services_migracion_multilinea.ejecutar_migracion
Códigos de salida: 0 OK | 1 abortado en precheck/ventana (sin cambios de datos) |
2 verificación fallida y cantidades restauradas | 3 verificación fallida y rollback incompleto.
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.mysql_pool import get_connection
from mpr import services_migracion_multilinea as svc


class Command(BaseCommand):
    help = (
        "Corre en un solo paso la migración MPR multi-línea: diagnóstico, precheck, snapshot + "
        "mysqldump, proveedores mpr_core_tables → mpr_maquina_linea_trazabilidad → "
        "mpr_roster_multi_turno → mpr_roster_lineas_apoyo, verificación y rollback automático de "
        "cantidades. Por defecto es una simulación de solo lectura."
    )

    def add_arguments(self, parser):
        parser.add_argument("base_empresa", type=str, help="Base de la empresa (ej: administranet92).")
        parser.add_argument("--apply", action="store_true", help="Ejecutar (sin esto: simulación, cero escrituras).")
        parser.add_argument(
            "--confirmo-ventana",
            action="store_true",
            help="Confirmo que la carga móvil y la aprobación de partes están pausadas (obligatorio con --apply).",
        )
        parser.add_argument(
            "--backup-dir",
            default="backups/mpr_migrar_multilinea",
            help="Carpeta del mysqldump (default: backups/mpr_migrar_multilinea).",
        )
        parser.add_argument("--mysqldump-bin", default="mysqldump", help="Binario de mysqldump.")
        parser.add_argument("--json", action="store_true", help="Imprimir el reporte en JSON.")

    def handle(self, *args, **options):
        base = (options.get("base_empresa") or "").strip()
        if not base:
            raise CommandError("Indique base_empresa (ej: administranet92).")
        opciones = svc.Opciones(
            base=base,
            apply=bool(options.get("apply")),
            confirmo_ventana=bool(options.get("confirmo_ventana")),
            backup_dir=options.get("backup_dir") or "backups/mpr_migrar_multilinea",
            mysqldump_bin=options.get("mysqldump_bin") or "mysqldump",
        )
        if opciones.apply and not opciones.confirmo_ventana:
            raise CommandError(
                "--apply exige --confirmo-ventana: pausá la carga móvil y la aprobación de partes antes de correrlo.",
                returncode=svc.EXIT_PRECHECK,
            )
        db_cfg = dict(settings.DATABASES.get("mysql") or {})
        with get_connection(base) as conn:
            rep = svc.ejecutar_migracion(conn, opciones, db_cfg)
        if options.get("json"):
            self.stdout.write(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        else:
            self.stdout.write(svc.formatear_reporte(rep))
        code = int(rep.get("exit_code") or 0)
        if code:
            raise CommandError(rep.get("resultado") or "Falló la migración.", returncode=code)
