-- MPR: líneas de apoyo de un turno asignado. Ejecutar por empresa tras
-- mpr_core_tables, mpr_maquina_linea_trazabilidad y mpr_roster_multi_turno.
-- No modifica las filas de roster ni su línea principal/habitual.
CREATE TABLE IF NOT EXISTS mpr_roster_linea_apoyo (
    id_mpr_roster_dia BIGINT NOT NULL,
    id_mpr_linea BIGINT NOT NULL,
    PRIMARY KEY (id_mpr_roster_dia, id_mpr_linea),
    KEY idx_mpr_roster_apoyo_linea (id_mpr_linea),
    CONSTRAINT fk_mpr_roster_apoyo_dia FOREIGN KEY (id_mpr_roster_dia)
        REFERENCES mpr_roster_dia (id_mpr_roster_dia) ON DELETE CASCADE,
    CONSTRAINT fk_mpr_roster_apoyo_linea FOREIGN KEY (id_mpr_linea)
        REFERENCES mpr_linea (id_mpr_linea) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='Líneas de apoyo por operario, fecha y turno';
