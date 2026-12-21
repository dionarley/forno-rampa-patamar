"""Testes do carregamento CAD (STL/DXF/SVG/STEP) e integração com a peça.

Todas as fixtures (STL, DXF, SVG e STEP falso) são geradas em diretório
temporário em tempo de execução — nenhum arquivo binário é versionado.
"""

from __future__ import annotations

import json
import math
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import ezdxf
import trimesh

from forno_app.core.geometry import DEFAULT_SHAPE_FACTOR, INCH_MM, PX_TO_MM, WorkpieceSpec
from forno_app.core.profile import Profile, Segment
from forno_app.core.profile_scaler import ScalingPolicy, scale_profile
from forno_app.io import cad_loader
from forno_app.io.cad_loader import (
    CadBodyInfo,
    CadInspection,
    CadLoadError,
    CadMeshError,
    CadMissingDependencyError,
    detect_source_type,
    file_sha256,
    inspect_cad,
    load_cad_workpiece,
    step_backend_status,
    workpiece_from_inspection,
)


def _export_box_stl(path: Path, extents: tuple[float, float, float]) -> None:
    mesh = trimesh.creation.box(extents=extents)
    mesh.export(str(path))


class CadLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ------------------------------------------------------------------ STL
    def test_stl_closed_cube_volume_area_bbox_mass_and_section(self) -> None:
        path = self.tmp / "cubo.stl"
        _export_box_stl(path, (10.0, 20.0, 30.0))
        result = load_cad_workpiece(path, unit="mm")

        spec = result.workpiece
        self.assertEqual(spec.source_type, "stl")
        self.assertEqual(spec.geometria, "custom")
        self.assertTrue(spec.is_cad)
        self.assertEqual(spec.unidade_entrada, "mm")
        self.assertEqual(spec.source_path, str(path))
        self.assertEqual(spec.hash_sha256, file_sha256(path))
        self.assertEqual(len(spec.hash_sha256 or ""), 64)

        self.assertAlmostEqual(spec.volume_calculado_mm3(), 6000.0, places=4)
        self.assertAlmostEqual(spec.volume_cm3, 6.0, places=5)
        self.assertAlmostEqual(spec.area_superficial_cm2, 22.0, places=5)  # 2200 mm²
        self.assertEqual(spec.bbox_mm, (10.0, 20.0, 30.0))
        self.assertAlmostEqual(spec.razao_sv_cm, 22.0 / 6.0, places=5)
        # Seção estimada = fator × V/A (em mm): 2 × 6000 / 2200
        self.assertAlmostEqual(
            spec.secao_critica_estimada_mm,
            DEFAULT_SHAPE_FACTOR * 6000.0 / 2200.0,
            places=5,
        )
        self.assertAlmostEqual(spec.secao_critica_mm, spec.secao_critica_estimada_mm, places=6)
        self.assertAlmostEqual(spec.secao_critica_in, spec.secao_critica_mm / INCH_MM, places=6)
        # massa = volume_cm3 × densidade_g_cm3 / 1000 (7850 kg/m³ = 7,85 g/cm³)
        self.assertAlmostEqual(spec.massa_calculada_kg, 6.0 * 7.85 / 1000.0, places=6)
        self.assertAlmostEqual(spec.massa_efetiva_kg, 0.0471, places=6)

        self.assertIsNotNone(result.preview)
        self.assertGreaterEqual(len(result.preview.loops), 1)
        self.assertEqual(result.selected_body_index, None)
        self.assertIn("calculado via CAD", spec.origin_label_pt())
        self.assertIn("calculado via CAD", result.summary_pt())
        self.assertIn("watertight", " ".join(result.notes).lower())
        # JSON do resultado carrega workpiece + inspeção + notes.
        payload = result.to_dict()
        self.assertEqual(payload["workpiece"]["source_type"], "stl")
        self.assertEqual(payload["inspection"]["source_type"], "stl")
        self.assertGreater(len(payload["inspection"]["preview"]["loops"]), 0)

    def test_stl_closed_cylinder_within_one_percent(self) -> None:
        radius_mm = 10.0
        height_mm = 50.0
        mesh = trimesh.creation.cylinder(radius=radius_mm, height=height_mm, sections=64)
        path = self.tmp / "cilindro.stl"
        mesh.export(str(path))
        result = load_cad_workpiece(path, unit="mm")
        spec = result.workpiece

        vol_ref = math.pi * radius_mm ** 2 * height_mm
        area_ref = 2.0 * math.pi * radius_mm ** 2 + 2.0 * math.pi * radius_mm * height_mm
        vol_err = abs(spec.volume_calculado_mm3() - vol_ref) / vol_ref
        area_err = abs(spec.area_superficial_mm2 - area_ref) / area_ref
        self.assertLess(vol_err, 0.01)
        self.assertLess(area_err, 0.01)
        # Volume escrito em mm³ na malha (trimesh exporta STL SEM unidade).
        self.assertAlmostEqual(spec.volume_calculado_mm3(), spec.volume_cm3 * 1000.0, places=6)
        bx, by, bz = spec.bbox_mm
        self.assertAlmostEqual(bx, 2.0 * radius_mm, delta=0.05)
        self.assertAlmostEqual(by, 2.0 * radius_mm, delta=0.05)
        self.assertAlmostEqual(bz, height_mm, places=4)
        self.assertAlmostEqual(
            spec.secao_critica_estimada_mm,
            DEFAULT_SHAPE_FACTOR * spec.volume_calculado_mm3() / spec.area_superficial_mm2,
            places=6,
        )

    def test_stl_open_mesh_is_rejected_without_volume(self) -> None:
        mesh = trimesh.creation.box(extents=(10.0, 10.0, 10.0))
        mesh = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces[:-1], process=False)
        path = self.tmp / "aberto.stl"
        mesh.export(str(path))
        with self.assertRaises(CadMeshError) as ctx:
            load_cad_workpiece(path, unit="mm")
        self.assertIsInstance(ctx.exception, CadLoadError)
        message = str(ctx.exception).lower()
        self.assertTrue("watertight" in message or "fechada" in message, message)
        self.assertIn("não foi calculado", message)

    def test_stl_inverted_normals_are_rejected(self) -> None:
        mesh = trimesh.creation.box(extents=(10.0, 10.0, 10.0))
        mesh.invert()
        path = self.tmp / "invertido.stl"
        mesh.export(str(path))
        with self.assertRaises(CadMeshError) as ctx:
            load_cad_workpiece(path, unit="mm")
        message = str(ctx.exception).lower()
        self.assertIn("invert", message)
        self.assertIn("não foi calculado", message)

    def test_stl_units_mm_cm_in_and_section_scaling(self) -> None:
        path = self.tmp / "unidade.stl"
        _export_box_stl(path, (1.0, 1.0, 1.0))  # cubo unitário

        r_mm = load_cad_workpiece(path, unit="mm")
        r_cm = load_cad_workpiece(path, unit="cm")
        r_in = load_cad_workpiece(path, unit="in")

        self.assertAlmostEqual(r_mm.volume_mm3, 1.0, places=6)
        self.assertAlmostEqual(r_cm.volume_mm3, 1000.0, places=4)
        self.assertAlmostEqual(r_in.volume_mm3, INCH_MM ** 3, places=4)
        self.assertAlmostEqual(r_in.volume_mm3 / r_mm.volume_mm3, INCH_MM ** 3, places=3)
        self.assertAlmostEqual(r_cm.volume_mm3 / r_mm.volume_mm3, 10.0 ** 3, places=6)
        # Área superficial escala com fator²; seção crítica com fator¹.
        self.assertAlmostEqual(r_in.area_superficial_cm2 / r_mm.area_superficial_cm2, INCH_MM ** 2, places=4)
        self.assertAlmostEqual(r_in.secao_critica_mm / r_mm.secao_critica_mm, INCH_MM, places=4)
        self.assertAlmostEqual(r_cm.secao_critica_mm / r_mm.secao_critica_mm, 10.0, places=6)
        # Cubo de 1 in: seção = 2·V/A = lado/3 = 1/3 in (8,4667 mm).
        self.assertAlmostEqual(r_in.secao_critica_mm, INCH_MM / 3.0, places=5)
        self.assertAlmostEqual(r_in.workpiece.secao_critica_in, 1.0 / 3.0, places=5)
        # Massa em kg para cubo de 1 in de aço (7,85 g/cm³).
        self.assertAlmostEqual(r_in.massa_kg, (INCH_MM ** 3 / 1000.0) * 7.85 / 1000.0, places=6)
        self.assertEqual(r_in.workpiece.unidade_entrada, "in")
        self.assertAlmostEqual(r_in.bbox_mm[0], INCH_MM, places=4)

        # O impacto no SOAK do profile_scaler: mesmo arquivo lido em mm × in.
        policy = ScalingPolicy(
            enabled=True,
            soak_base_min=5.0,
            soak_min_per_in=60.0,
            soak_floor_min=0.0,
            soak_respect_base_min=True,
        )
        seg = Segment(
            name="Austenitização",
            target_c=850.0,
            ramp_rate_c_h=150.0,
            soak_min=1.0,
            scale_mode="geometry",
        )
        prof_mm = Profile(
            name="CAD mm",
            max_temp_c=850.0,
            segments=[seg],
            workpiece=r_mm.workpiece,
            scaling_policy=policy,
        )
        prof_in = Profile(
            name="CAD in",
            max_temp_c=850.0,
            segments=[Segment.from_dict(seg.to_dict())],
            workpiece=r_in.workpiece,
            scaling_policy=ScalingPolicy.from_dict(policy.to_dict()),
        )
        res_mm = scale_profile(prof_mm)
        res_in = scale_profile(prof_in)
        soak_mm = res_mm.profile.segments[0].soak_min
        soak_in = res_in.profile.segments[0].soak_min
        self.assertAlmostEqual(soak_mm, 5.0 + 60.0 * (1.0 / 3.0 / INCH_MM), places=4)  # ≈ 5,79 min
        self.assertAlmostEqual(soak_in, 5.0 + 60.0 * (1.0 / 3.0), places=4)           # = 25,0 min
        self.assertGreater(soak_in, soak_mm + 19.0)
        self.assertAlmostEqual(soak_in, 25.0, places=4)
        # O arquivo-base em mm permanece intacto (escalonamento não muta o original).
        self.assertEqual(prof_mm.segments[0].soak_min, 1.0)

    # ------------------------------------------------------------- 2D: DXF
    def _make_ring_dxf(self, path: Path, r_outer: float, r_inner: float) -> None:
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        msp.add_circle((0.0, 0.0), r_outer)
        msp.add_circle((0.0, 0.0), r_inner)
        doc.saveas(str(path))

    def test_dxf_ring_with_hole_extrusion_volume_mass_and_preview(self) -> None:
        r_out, r_in, ext = 20.0, 10.0, 5.0
        path = self.tmp / "anel.dxf"
        self._make_ring_dxf(path, r_out, r_in)

        inspection = inspect_cad(path, unit="mm")
        self.assertTrue(inspection.is_2d)
        self.assertEqual(inspection.source_type, "dxf")
        self.assertEqual(inspection.bodies, [])
        area_ref = math.pi * (r_out ** 2 - r_in ** 2)
        self.assertLess(abs(inspection.area_2d_mm2 - area_ref) / area_ref, 0.01)
        self.assertEqual(len(inspection.preview.loops), 2)

        # Sem extrusão o volume NÃO é inventado: erro explícito.
        with self.assertRaises(CadLoadError) as ctx:
            load_cad_workpiece(path, unit="mm")
        self.assertIn("extrus", str(ctx.exception).lower())
        with self.assertRaises(CadLoadError):
            load_cad_workpiece(path, unit="mm", extrusion_mm=0.0)
        with self.assertRaises(CadLoadError):
            load_cad_workpiece(path, unit="mm", extrusion_mm=-3.0)

        result = load_cad_workpiece(path, unit="mm", extrusion_mm=ext)
        spec = result.workpiece
        self.assertEqual(spec.source_type, "dxf")
        self.assertTrue(spec.is_2d_cad)
        self.assertEqual(spec.extrusao_mm, ext)
        self.assertEqual(spec.bbox_mm, (2 * r_out, 2 * r_out, ext))
        self.assertAlmostEqual(spec.area_2d_mm2, area_ref, delta=area_ref * 0.01)
        vol_ref = area_ref * ext
        self.assertLess(abs(spec.volume_calculado_mm3() - vol_ref) / vol_ref, 0.01)
        self.assertAlmostEqual(spec.volume_cm3, vol_ref / 1000.0, delta=vol_ref / 1000.0 * 0.01)
        # Área superficial do sólido extrudado: 2×A + perímetro×extrusão.
        perim_ref = 2.0 * math.pi * (r_out + r_in)
        area_surf_ref = 2.0 * area_ref + perim_ref * ext
        self.assertLess(abs(spec.area_superficial_mm2 - area_surf_ref) / area_surf_ref, 0.01)
        mass_ref = (vol_ref / 1000.0) * 7.85 / 1000.0
        self.assertLess(abs(spec.massa_efetiva_kg - mass_ref) / mass_ref, 0.01)
        # Massa com densidade customizada.
        r_alu = load_cad_workpiece(path, unit="mm", extrusion_mm=ext, densidade_kg_m3=2700.0)
        self.assertLess(
            abs(r_alu.massa_kg - (vol_ref / 1000.0) * 2.7 / 1000.0) / r_alu.massa_kg, 0.01
        )
        self.assertAlmostEqual(spec.massa_efetiva_kg / r_alu.massa_kg, 7850.0 / 2700.0, places=4)
        self.assertEqual(len(result.preview.loops), 2)
        self.assertIn("externo − ilhas", " ".join(result.notes))

    def test_dxf_polyline_and_hole_even_odd(self) -> None:
        path = self.tmp / "placa.dxf"
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (40, 0), (40, 30), (0, 30)], close=True)
        msp.add_circle((20, 15), 5.0)
        # Polilinha aberta não deve virar contorno.
        msp.add_lwpolyline([(0, 0), (5, 0), (5, 5)], close=False)
        doc.saveas(str(path))
        ext = 4.0
        result = load_cad_workpiece(path, unit="mm", extrusion_mm=ext)
        area_ref = 40.0 * 30.0 - math.pi * 25.0
        self.assertLess(abs(result.workpiece.area_2d_mm2 - area_ref) / area_ref, 0.01)
        self.assertLess(
            abs(result.workpiece.volume_mm3 - area_ref * ext) / (area_ref * ext), 0.01
        )
        self.assertEqual(len(result.preview.loops), 2)

    def test_dxf_inches_conversion_matches_mm_geometry(self) -> None:
        path_in = self.tmp / "anel_in.dxf"
        path_mm = self.tmp / "anel_mm.dxf"
        self._make_ring_dxf(path_in, 1.0, 0.5)
        self._make_ring_dxf(path_mm, INCH_MM, INCH_MM / 2.0)
        a = load_cad_workpiece(path_in, unit="in", extrusion_mm=2.0)
        b = load_cad_workpiece(path_mm, unit="mm", extrusion_mm=2.0)
        self.assertAlmostEqual(a.workpiece.area_2d_mm2, b.workpiece.area_2d_mm2, places=6)
        self.assertAlmostEqual(a.workpiece.volume_mm3, b.workpiece.volume_mm3, places=5)
        self.assertAlmostEqual(a.workpiece.secao_critica_mm, b.workpiece.secao_critica_mm, places=5)
        self.assertEqual(a.workpiece.unidade_entrada, "in")
        self.assertAlmostEqual(a.workpiece.bbox_mm[0], 2.0 * INCH_MM, places=4)

    def test_dxf_without_closed_contours_or_invalid_unit_fails(self) -> None:
        path = self.tmp / "vazio.dxf"
        doc = ezdxf.new("R2010")
        doc.modelspace().add_line((0, 0), (10, 0))
        doc.saveas(str(path))
        with self.assertRaises(CadLoadError) as ctx:
            inspect_cad(path, unit="mm")
        self.assertIn("contornos fechados", str(ctx.exception))
        # Unidade px só vale para SVG; unidade desconhecida é rejeitada.
        self._make_ring_dxf(self.tmp / "anel.dxf", 10.0, 5.0)
        with self.assertRaises(CadLoadError):
            inspect_cad(self.tmp / "anel.dxf", unit="px")
        with self.assertRaises(CadLoadError):
            inspect_cad(self.tmp / "anel.dxf", unit="polegada")

    # ------------------------------------------------------------- 2D: SVG
    def _write_svg(self, path: Path, body: str) -> None:
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
            f"{body}</svg>",
            encoding="utf-8",
        )

    def test_svg_ring_circles_transform_extrusion_and_units(self) -> None:
        path = self.tmp / "anel.svg"
        self._write_svg(
            path,
            '<g transform="translate(50,50)"><circle r="20"/><circle r="10"/></g>',
        )
        ext = 5.0
        result = load_cad_workpiece(path, unit="mm", extrusion_mm=ext)
        spec = result.workpiece
        area_ref = math.pi * (20.0 ** 2 - 10.0 ** 2)
        vol_ref = area_ref * ext
        self.assertEqual(spec.source_type, "svg")
        self.assertEqual(spec.geometria, "custom")
        self.assertTrue(spec.is_2d_cad)
        self.assertAlmostEqual(spec.extrusao_mm, ext)
        self.assertAlmostEqual(spec.area_2d_mm2, area_ref, delta=area_ref * 0.01)
        self.assertAlmostEqual(spec.volume_mm3, vol_ref, delta=vol_ref * 0.01)
        mass_ref = (vol_ref / 1000.0) * 7.85 / 1000.0
        self.assertLess(abs(spec.massa_efetiva_kg - mass_ref) / mass_ref, 0.01)
        self.assertEqual(len(result.preview.loops), 2)
        self.assertEqual(spec.bbox_mm, (40.0, 40.0, ext))

        # Mesmo SVG em "px": converte a 96 dpi (25,4/96 mm por px).
        res_px = load_cad_workpiece(path, unit="px", extrusion_mm=ext)
        s_px = res_px.workpiece
        self.assertEqual(s_px.unidade_entrada, "px")
        # A extrusão é sempre informada em mm; no plano XY o SVG em px escala por
        # PX_TO_MM (25,4/96 mm/px), então área e volume escalam com fator².
        self.assertAlmostEqual(s_px.area_2d_mm2 / spec.area_2d_mm2, PX_TO_MM ** 2, places=5)
        self.assertAlmostEqual(s_px.volume_mm3 / spec.volume_mm3, PX_TO_MM ** 2, places=5)
        self.assertAlmostEqual(s_px.bbox_mm[0] / spec.bbox_mm[0], PX_TO_MM, places=5)
        self.assertAlmostEqual(s_px.bbox_mm[2], ext)
        # Seção estimada continua sendo exatamente fator × V / A do sólido 2D.
        self.assertAlmostEqual(
            s_px.secao_critica_mm,
            DEFAULT_SHAPE_FACTOR * s_px.volume_mm3 / s_px.area_superficial_mm2,
            places=6,
        )
        self.assertNotAlmostEqual(s_px.secao_critica_mm, spec.secao_critica_mm, places=3)

        # Em "in": raio 1 in e 0,5 in produz o mesmo sólido que 25,4 e 12,7 mm.
        path_in = self.tmp / "anel_in.svg"
        path_mm = self.tmp / "anel_mm.svg"
        self._write_svg(path_in, '<circle cx="0" cy="0" r="1"/><circle cx="0" cy="0" r="0.5"/>')
        self._write_svg(path_mm, '<circle cx="0" cy="0" r="25.4"/><circle cx="0" cy="0" r="12.7"/>')
        a = load_cad_workpiece(path_in, unit="in", extrusion_mm=2.0)
        b = load_cad_workpiece(path_mm, unit="mm", extrusion_mm=2.0)
        self.assertAlmostEqual(a.workpiece.volume_mm3, b.workpiece.volume_mm3, places=4)
        self.assertAlmostEqual(a.workpiece.secao_critica_mm, b.workpiece.secao_critica_mm, places=5)

    def test_svg_path_with_hole_and_scale_translate_transform(self) -> None:
        path = self.tmp / "placa.svg"
        # Quadrado externo 20×20 com furo 10×10 (sentido oposto) e transform.
        self._write_svg(
            path,
            '<path transform="translate(5,5) scale(2)" '
            'd="M 0 0 L 10 0 L 10 10 L 0 10 Z M 2.5 2.5 L 2.5 7.5 L 7.5 7.5 L 7.5 2.5 Z"/>',
        )
        result = load_cad_workpiece(path, unit="mm", extrusion_mm=3.0)
        # Após scale(2): externo 20×20 = 400; furo 10×10 = 100 → líquida 300 mm².
        self.assertAlmostEqual(result.workpiece.area_2d_mm2, 300.0, places=6)
        self.assertAlmostEqual(result.workpiece.volume_mm3, 900.0, places=6)
        self.assertAlmostEqual(result.workpiece.bbox_mm[0], 20.0, places=6)
        self.assertAlmostEqual(result.workpiece.bbox_mm[1], 20.0, places=6)
        self.assertAlmostEqual(result.workpiece.bbox_mm[2], 3.0, places=6)
        self.assertEqual(len(result.preview.loops), 2)

    def test_svg_arc_rect_and_ellipse_and_invalid_svg(self) -> None:
        path = self.tmp / "formas.svg"
        self._write_svg(
            path,
            '<rect x="0" y="0" width="20" height="10"/>'
            '<ellipse cx="50" cy="5" rx="5" ry="2"/>'
            '<polygon points="0,30 10,30 10,40 0,40"/>',
        )
        result = load_cad_workpiece(path, unit="mm", extrusion_mm=1.0)
        self.assertGreater(result.workpiece.area_2d_mm2, 200.0)
        self.assertEqual(len(result.preview.loops), 3)
        # Path com arco fechando um semicírculo (A).
        path_arc = self.tmp / "arco.svg"
        self._write_svg(
            path_arc,
            '<path d="M 0 0 L 20 0 A 10 10 0 0 1 0 0 Z"/>',
        )
        res_arc = load_cad_workpiece(path_arc, unit="mm", extrusion_mm=1.0)
        self.assertAlmostEqual(res_arc.workpiece.area_2d_mm2, math.pi * 100.0 / 2.0, delta=2.0)

        bad = self.tmp / "ruim.svg"
        bad.write_text("<svg xmlns='http://www.w3.org/2000/svg'><line x1='0' y1='0' x2='1' y2='1'/></svg>")
        with self.assertRaises(CadLoadError):
            inspect_cad(bad, unit="mm")
        not_xml = self.tmp / "naoxml.svg"
        not_xml.write_text("<svg><circle")
        with self.assertRaises(CadLoadError):
            inspect_cad(not_xml, unit="mm")

    # ----------------------------------------------- seção: fator e override
    def test_shape_factor_and_manual_section_override(self) -> None:
        path = self.tmp / "cubo.stl"
        _export_box_stl(path, (10.0, 20.0, 30.0))
        base = load_cad_workpiece(path, unit="mm", fator_forma_secao=2.0)
        self.assertAlmostEqual(base.secao_critica_mm, 2.0 * 6000.0 / 2200.0, places=5)
        self.assertAlmostEqual(base.workpiece.fator_forma_secao, 2.0)

        factor3 = load_cad_workpiece(path, unit="mm", fator_forma_secao=3.0)
        self.assertAlmostEqual(factor3.secao_critica_mm, 3.0 * 6000.0 / 2200.0, places=5)

        overridden = load_cad_workpiece(path, unit="mm", secao_override_mm=12.5)
        spec = overridden.workpiece
        self.assertEqual(spec.espessura_secao_mm, 12.5)
        self.assertEqual(spec.secao_critica_override_mm, 12.5)
        self.assertAlmostEqual(spec.secao_critica_mm, 12.5)
        self.assertAlmostEqual(spec.espessura_secao_efetiva_mm, 12.5)
        # A estimativa CAD original continua disponível separadamente.
        self.assertAlmostEqual(spec.secao_critica_estimada_mm, 2.0 * 6000.0 / 2200.0, places=5)
        self.assertIn("override manual", spec.origin_label_pt())
        self.assertIn("calculado via CAD", base.workpiece.origin_label_pt())

        with self.assertRaises(CadLoadError):
            load_cad_workpiece(path, unit="mm", fator_forma_secao=0.0)

    def test_inspection_reuse_for_extrusion_change_without_rereading(self) -> None:
        path = self.tmp / "anel.dxf"
        self._make_ring_dxf(path, 20.0, 10.0)
        inspection = inspect_cad(path, unit="mm")
        r5 = workpiece_from_inspection(inspection, extrusion_mm=5.0)
        r10 = workpiece_from_inspection(inspection, extrusion_mm=10.0)
        self.assertAlmostEqual(r10.workpiece.volume_mm3 / r5.workpiece.volume_mm3, 2.0, places=9)
        self.assertEqual(r10.workpiece.extrusao_mm, 10.0)
        self.assertEqual(r10.workpiece.bbox_mm[2], 10.0)
        # massa escala junto com o volume; seção também (S/V muda com a extrusão).
        self.assertAlmostEqual(
            r10.workpiece.massa_efetiva_kg / r5.workpiece.massa_efetiva_kg, 2.0, places=9
        )
        self.assertNotAlmostEqual(
            r10.workpiece.secao_critica_mm, r5.workpiece.secao_critica_mm, places=3
        )
        with self.assertRaises(CadLoadError):
            workpiece_from_inspection(inspection, extrusion_mm=None)

    # -------------------------------------------------------------- STEP
    def test_step_missing_dependency_is_graceful(self) -> None:
        fake = self.tmp / "peca.step"
        fake.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\n", encoding="ascii")

        def _raise_import() -> object:
            raise ImportError("cadquery simulado ausente")

        with unittest.mock.patch.object(cad_loader, "_get_cadquery", _raise_import), unittest.mock.patch.object(
            cad_loader, "_get_ocp_step_reader", _raise_import
        ):
            available, detail = step_backend_status()
            self.assertFalse(available)
            self.assertIn("step", detail.lower())
            with self.assertRaises(CadMissingDependencyError) as ctx:
                inspect_cad(fake, unit="mm")
            message = str(ctx.exception)
            self.assertIsInstance(ctx.exception, CadLoadError)
            self.assertIn("opcional", message.lower())
            self.assertIn("step", message.lower())
            self.assertIn("cadquery", message.lower())
            with self.assertRaises(CadMissingDependencyError):
                load_cad_workpiece(fake, unit="mm")
            # O restante do app segue funcionando (STL não depende de STEP).
            stl = self.tmp / "cubo.stl"
            _export_box_stl(stl, (2.0, 2.0, 2.0))
            self.assertAlmostEqual(load_cad_workpiece(stl, unit="mm").volume_mm3, 8.0, places=6)

    def test_step_multibody_sum_and_single_body_selection(self) -> None:
        # Simula um STEP com dois sólidos sem depender de OCC/cadquery.
        b0 = CadBodyInfo(
            index=0,
            name="Corpo 1",
            volume_mm3=1000.0,
            area_mm2=600.0,
            bbox_min_mm=(0.0, 0.0, 0.0),
            bbox_max_mm=(10.0, 10.0, 10.0),
        )
        b1 = CadBodyInfo(
            index=1,
            name="Corpo 2",
            volume_mm3=8000.0,
            area_mm2=2400.0,
            bbox_min_mm=(20.0, 0.0, 0.0),
            bbox_max_mm=(40.0, 20.0, 20.0),
        )
        fake = self.tmp / "dois.step"
        fake.write_text("ISO-10303-21;", encoding="ascii")
        inspection = CadInspection(
            source_type="step",
            source_path=str(fake),
            hash_sha256=file_sha256(fake),
            unit="mm",
            is_2d=False,
            bbox_mm=(40.0, 20.0, 20.0),
            bodies=[b0, b1],
        )

        total = workpiece_from_inspection(inspection)
        self.assertEqual(total.workpiece.source_type, "step")
        self.assertIsNone(total.selected_body_index)
        self.assertAlmostEqual(total.workpiece.volume_mm3, 9000.0)
        # Área somada: (600 + 2400) mm² = 30 cm²; seção = 2 × 9000 / 3000 = 6 mm.
        self.assertAlmostEqual(total.workpiece.area_superficial_cm2, 30.0)
        self.assertAlmostEqual(total.workpiece.massa_efetiva_kg, 9.0 * 7.85 / 1000.0, places=6)
        self.assertAlmostEqual(total.workpiece.secao_critica_mm, 6.0, places=6)
        self.assertEqual(total.workpiece.bbox_mm, (40.0, 20.0, 20.0))

        only_b1 = workpiece_from_inspection(inspection, body_index=1)
        self.assertEqual(only_b1.selected_body_index, 1)
        self.assertAlmostEqual(only_b1.workpiece.volume_mm3, 8000.0)
        self.assertAlmostEqual(only_b1.workpiece.area_superficial_cm2, 24.0)
        self.assertEqual(only_b1.workpiece.bbox_mm, (20.0, 20.0, 20.0))
        self.assertAlmostEqual(only_b1.workpiece.secao_critica_mm, 2.0 * 8000.0 / 2400.0, places=6)
        self.assertIn("corpo 2", only_b1.preview.label.lower())
        with self.assertRaises(CadLoadError):
            workpiece_from_inspection(inspection, body_index=2)
        with self.assertRaises(CadLoadError):
            workpiece_from_inspection(inspection, body_index=-1)

    # --------------------------------------------- JSON, hash e reprodutibilidade
    def test_json_roundtrip_persists_cad_metadata_even_if_file_moves(self) -> None:
        path = self.tmp / "anel.dxf"
        self._make_ring_dxf(path, 20.0, 10.0)
        result = load_cad_workpiece(path, unit="mm", extrusion_mm=5.0, secao_override_mm=9.0)
        spec = result.workpiece
        spec.massa_kg = None  # massa calculada
        data = spec.to_dict()

        for key in (
            "source_type",
            "source_path",
            "hash_sha256",
            "unidade_entrada",
            "extrusao_mm",
            "area_2d_mm2",
            "area_superficial_cm2",
            "bbox_mm",
            "volume_mm3",
            "volume_cm3",
            "razao_sv_cm",
            "fator_forma_secao",
            "espessura_secao_mm",
            "secao_critica_override_mm",
            "secao_critica_mm",
            "secao_critica_estimada_mm",
            "massa_kg",
            "massa_override",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["source_type"], "dxf")
        self.assertEqual(data["hash_sha256"], file_sha256(path))
        self.assertEqual(data["unidade_entrada"], "mm")
        self.assertEqual(data["extrusao_mm"], 5.0)
        self.assertEqual(data["espessura_secao_mm"], 9.0)
        self.assertEqual(data["secao_critica_mm"], 9.0)
        self.assertFalse(data["massa_override"])

        restored = WorkpieceSpec.from_dict(json.loads(json.dumps(data)))
        self.assertEqual(restored.to_dict(), data)
        self.assertTrue(restored.is_cad)
        self.assertEqual(restored.source_type, "dxf")
        self.assertEqual(restored.secao_critica_mm, 9.0)
        self.assertAlmostEqual(restored.volume_cm3, spec.volume_cm3, places=6)
        self.assertAlmostEqual(restored.massa_efetiva_kg, spec.massa_efetiva_kg, places=6)

        # Persistência em Profile (schema v2) e recarga após o CAD "sumir".
        profile = Profile(
            name="Perfil com CAD",
            max_temp_c=850.0,
            segments=[
                Segment(
                    name="Austenitização",
                    target_c=850.0,
                    ramp_rate_c_h=150.0,
                    soak_min=30.0,
                    scale_mode="geometry",
                )
            ],
            workpiece=restored,
            scaling_policy=ScalingPolicy(enabled=True),
        )
        dumped = profile.to_json()
        reloaded = Profile.from_json(dumped)
        self.assertEqual(reloaded.workpiece.to_dict(), restored.to_dict())
        self.assertEqual(reloaded.to_dict()["workpiece"]["source_type"], "dxf")
        self.assertEqual(reloaded.to_dict()["schema_version"], 2)

        # Move/apaga o arquivo CAD: as métricas persistidas continuam válidas.
        path.unlink()
        still = Profile.from_dict(json.loads(dumped))
        self.assertAlmostEqual(still.workpiece.volume_cm3, spec.volume_cm3, places=6)
        self.assertEqual(still.workpiece.secao_critica_mm, 9.0)
        self.assertFalse(path.exists())

    def test_legacy_v1_profile_and_manual_workpiece_unchanged(self) -> None:
        legacy = {
            "schema_version": 1,
            "name": "Legado v1",
            "description": "",
            "material": "SAE 4140",
            "max_temp_c": 850.0,
            "segments": [
                {
                    "name": "Rampa",
                    "target_c": 850.0,
                    "ramp_rate_c_h": 200.0,
                    "soak_min": 30.0,
                    "cooling_rate_c_h": 120.0,
                    "cooling_end_c": 80.0,
                    "controlled_cooling": False,
                }
            ],
        }
        profile = Profile.from_dict(legacy)
        self.assertIsNone(profile.workpiece)
        manual = WorkpieceSpec(
            material_liga="SAE_4140",
            geometria="cilindro_solido",
            diametro_mm=50.0,
            comprimento_mm=300.0,
        )
        self.assertFalse(manual.is_cad)
        self.assertEqual(manual.source_type, "manual")
        self.assertAlmostEqual(manual.massa_efetiva_kg, math.pi * 6.25 * 30.0 * 7.85 / 1000.0, places=4)
        self.assertAlmostEqual(manual.secao_critica_mm, 25.0)
        self.assertNotIn("CAD", manual.origin_label_pt())

    # ----------------------------------------------------- utilitários/erros
    def test_path_detection_hash_and_error_messages(self) -> None:
        self.assertEqual(detect_source_type("x.stl"), "stl")
        self.assertEqual(detect_source_type("x.STEP"), "step")
        self.assertEqual(detect_source_type("x.stp"), "step")
        self.assertEqual(detect_source_type("x.DXF"), "dxf")
        self.assertEqual(detect_source_type("x.svg"), "svg")
        with self.assertRaises(CadLoadError):
            detect_source_type("x.obj")
        with self.assertRaises(CadLoadError):
            inspect_cad(self.tmp / "nao_existe.stl", unit="mm")

        path = self.tmp / "cubo.stl"
        _export_box_stl(path, (5.0, 5.0, 5.0))
        h1 = file_sha256(path)
        self.assertEqual(len(h1), 64)
        _export_box_stl(path, (6.0, 6.0, 6.0))
        self.assertNotEqual(file_sha256(path), h1)

        corrupt = self.tmp / "corrupto.stl"
        corrupt.write_bytes(b"isto nao e um stl binario valido")
        with self.assertRaises(CadLoadError):
            load_cad_workpiece(corrupt, unit="mm")


if __name__ == "__main__":
    unittest.main()
