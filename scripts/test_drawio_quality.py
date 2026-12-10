"""Source geometry guards; no desktop renderer is started by these tests."""

import contextlib
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch


def diagram(label="入口", edge_style="noEdgeStyle=1;", points=((200, 130),)):
    model = ET.Element("mxGraphModel", pageWidth="600", pageHeight="400")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")
    for ident, value, x, y in (("a", label, 20, 100), ("b", "存储", 380, 100)):
        cell = ET.SubElement(root, "mxCell", id=ident, value=value, vertex="1", parent="1",
                             style="whiteSpace=wrap;fontSize=14;spacing=8;")
        ET.SubElement(cell, "mxGeometry", x=str(x), y=str(y), width="120", height="60")
    edge = ET.SubElement(root, "mxCell", id="ab", value="调用", edge="1", parent="1",
                         source="a", target="b",
                         style=edge_style + "exitX=1;exitY=0.5;entryX=0;entryY=0.5;fontSize=12;")
    geometry = ET.SubElement(edge, "mxGeometry", relative="1")
    array = ET.SubElement(geometry, "Array", {"as": "points"})
    for x, y in points:
        ET.SubElement(array, "mxPoint", x=str(x), y=str(y))
    return model


def add_vertex(model, ident, x, y, width=50, height=50, value=""):
    cell = ET.SubElement(model.find("root"), "mxCell", id=ident, vertex="1", parent="1",
                         value=value, style="fontSize=12;")
    ET.SubElement(cell, "mxGeometry", x=str(x), y=str(y), width=str(width), height=str(height))
    return cell


def add_route(model, ident, *points):
    cell = ET.SubElement(model.find("root"), "mxCell", id=ident, edge="1", parent="1",
                         style="noEdgeStyle=1;")
    geometry = ET.SubElement(cell, "mxGeometry", relative="1")
    for role, (x, y) in (("sourcePoint", points[0]), ("targetPoint", points[-1])):
        ET.SubElement(geometry, "mxPoint", {"as": role, "x": str(x), "y": str(y)})
    waypoints = ET.SubElement(geometry, "Array", {"as": "points"})
    for x, y in points[1:-1]:
        ET.SubElement(waypoints, "mxPoint", x=str(x), y=str(y))
    return cell


class DrawioQualityTest(unittest.TestCase):
    def check(self, model, *, flow_layout=False):
        from drawio_quality import check_drawio_quality
        return check_drawio_quality(ET.tostring(model, encoding="unicode"), flow_layout=flow_layout)

    def test_flow_warns_only_when_curves_and_polylines_are_mixed(self):
        model = diagram(points=())
        root = model.find("root")
        first = root.find("mxCell[@id='ab']")
        base_style = first.get("style")
        root.find("mxCell[@id='b']/mxGeometry").set("y", "220")
        add_vertex(model, "c", 20, 315, 120, 60)
        add_vertex(model, "d", 380, 315, 120, 60)
        second = ET.SubElement(root, "mxCell", id="cd", source="c", target="d", edge="1", parent="1",
                               style=base_style + "rounded=1;")
        ET.SubElement(second, "mxGeometry", relative="1")
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

        first.set("style", base_style + "curved=1;")
        mixed = self.check(model, flow_layout=True)
        self.assertEqual(mixed["problems"], [])
        self.assertRegex(mixed["layoutWarnings"][0], r"edge_mixed_routing: .*ab.*cd")
        self.assertIn("endpoint arrow", " ".join(mixed["unchecked"]))
        self.assertNotIn("layoutWarnings", self.check(model))

        second.set("visible", "0")
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])
        second.set("visible", "1")
        second.set("style", "edgeStyle=orthogonalEdgeStyle;curved=1;")
        curved = self.check(model, flow_layout=True)
        self.assertEqual(curved["layoutWarnings"], [])
        self.assertEqual(sum("endpoint arrow" in finding for finding in curved["unchecked"]), 2)

        second.set("style", base_style + "bezier=1;")
        all_curves = self.check(model, flow_layout=True)
        self.assertEqual(all_curves["layoutWarnings"], [])
        self.assertEqual(sum("endpoint arrow" in finding for finding in all_curves["unchecked"]), 2)
        first.set("style", base_style)
        self.assertIn("edge_mixed_routing: cd", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))

    def test_bezier_control_polygon_is_not_measured_as_the_rendered_curve(self):
        # The cubic only reaches y=220. The control polygon reaches y=250.
        model = diagram(edge_style="noEdgeStyle=1;bezier=1;", points=((180, 250), (340, 250)))
        model.find("root/mxCell[@id='ab']").set("value", "")
        add_vertex(model, "obstacle", 225, 240, 65, 20)
        for flow_layout in (False, True):
            with self.subTest(flow_layout=flow_layout):
                report = self.check(model, flow_layout=flow_layout)
                self.assertEqual(report["problems"], [])
                self.assertIn("ab: curved route and endpoint arrow", " ".join(report["unchecked"]))

    def test_flow_rounded_corner_contact_requires_review_but_straight_intersection_fails(self):
        model = diagram(points=((200, 130), (200, 200), (330, 200), (330, 130)))
        edge = model.find("root/mxCell[@id='ab']")
        edge.set("value", "")
        base = edge.get("style")
        obstacle = add_vertex(model, "obstacle", 194.5, 196, 6, 12).find("mxGeometry")
        for rounding in ("", "rounded=1;", "rounded=0;"):
            with self.subTest(rounding=rounding):
                edge.set("style", base + rounding)
                report = self.check(model, flow_layout=True)
                self.assertEqual(bool(report["problems"]), rounding == "rounded=0;")
                self.assertEqual(any("ab: rounded bend near obstacle" in p for p in report["unchecked"]),
                                 rounding != "rounded=0;")

        edge.set("style", base)
        obstacle.set("x", "250")
        report = self.check(model, flow_layout=True)
        self.assertIn("edge_node: ab intersects obstacle", " ".join(report["problems"]))

    def test_flow_warns_of_arrow_without_target_but_allows_free_line(self):
        model = diagram(points=())
        edge = model.find("root/mxCell[@id='ab']")
        edge.attrib.pop("target")
        edge.set("value", "")
        geometry = edge.find("mxGeometry")
        ET.SubElement(geometry, "mxPoint", x="353", y="130", **{"as": "targetPoint"})
        base = edge.get("style")
        warning = "edge_arrow_connection: ab has an arrow without an attached target"
        self.assertIn(warning, " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))
        self.assertNotIn("layoutWarnings", self.check(model))

        edge.set("style", base + "endArrow=none;")
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])
        edge.set("style", base)
        edge.attrib.pop("source")
        ET.SubElement(geometry, "mxPoint", x="140", y="130", **{"as": "sourcePoint"})
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

    def test_flow_warns_of_fixed_arrow_inside_rectangle_but_allows_projected_and_boundary_ports(self):
        model = diagram(points=())
        root = model.find("root")
        edge = root.find("mxCell[@id='ab']")
        edge.set("value", "")
        base = edge.get("style")
        inside = base.replace("entryX=0;entryY=0.5;", "entryX=0.5;entryY=0.35;")
        for routing in ("", "curved=1;", "bezier=1;"):
            with self.subTest(routing=routing):
                edge.set("style", inside + "entryPerimeter=0;" + routing)
                result = self.check(model, flow_layout=True)
                self.assertEqual(result["problems"], [])
                self.assertIn("edge_arrow_connection: ab has a fixed arrow port inside b", " ".join(result["layoutWarnings"]))
        for style in (base + "entryPerimeter=0;", inside + "entryPerimeter=1;",
                      inside + "entryPerimeter=0;endArrow=none;"):
            with self.subTest(style=style):
                edge.set("style", style)
                self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])
        root.find("mxCell[@id='b']").set("style", "rhombus;")
        edge.set("style", inside + "entryPerimeter=0;curved=1;")
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

    def test_flow_reports_missing_branch_text_on_rectangles_and_diamonds(self):
        model = diagram(points=())
        root = model.find("root")
        source = root.find("mxCell[@id='a']")
        first = root.find("mxCell[@id='ab']")
        first.set("value", "有 PV 号")
        add_vertex(model, "c", 255, 255, 120, 60, "没有 PV 号")
        branch = ET.SubElement(root, "mxCell", id="ac", source="a", target="c", edge="1", parent="1",
                               style="edgeStyle=orthogonalEdgeStyle;html=1;", value="<div>&nbsp;<br></div>")
        ET.SubElement(branch, "mxGeometry", relative="1")
        for shape in ("", "rhombus;"):
            with self.subTest(shape=shape):
                source.set("style", shape)
                warnings = self.check(model, flow_layout=True)["layoutWarnings"]
                self.assertIn("branch_label: ac (a -> c)", " ".join(warnings))
                self.assertNotIn("branch_label: ab", " ".join(warnings))
        self.assertNotIn("layoutWarnings", self.check(model))

        branch.set("value", "无 PV 号")
        self.assertNotIn("branch_label", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))
        branch.set("style", "edgeStyle=orthogonalEdgeStyle;noLabel=1;")
        self.assertIn("branch_label: ac", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))
        label = ET.SubElement(root, "mxCell", id="ac-text", parent="ac", vertex="1", value="无 PV 号",
                              style="edgeLabel;html=1;")
        ET.SubElement(label, "mxGeometry", relative="1")
        self.assertNotIn("branch_label", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))
        label.set("visible", "0")
        self.assertIn("branch_label: ac", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))
        branch.set("target", "b")
        self.assertNotIn("branch_label", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))

    def test_flow_branch_label_must_be_visible_in_rich_text(self):
        model = diagram(points=())
        root = model.find("root")
        add_vertex(model, "c", 255, 255, 120, 60)
        branch = ET.SubElement(root, "mxCell", id="ac", source="a", target="c", edge="1", parent="1",
                               style="edgeStyle=orthogonalEdgeStyle;html=1;")
        ET.SubElement(branch, "mxGeometry", relative="1")
        for value, verdict in (
                ('<span style="DISPLAY: none !important"><b>否</b><br></span>', "missing"),
                ('<span hidden>否</span>', "missing"),
                ('<span style="visibility:hidden">否</span>', "missing"),
                ('<span style="display:none">草稿</span><span>否</span>', "present"),
                ('<span hidden>草稿</span><wbr><span>否</span>', "unchecked"),
                ('<span style="visibility:hidden"><span style="visibility:visible">否</span></span>', "present"),
                ('<span style="visibility:hidden;opacity:0"><span style="visibility:visible">否</span></span>',
                 "missing"),
                ('<span style="opacity:0% !important"><span style="opacity:1">否</span></span>', "missing"),
                ('<span class="custom" style="visibility:hidden"><span style="visibility:visible">否</span></span>',
                 "unchecked"),
                ('<span style="display:none !unknown">否</span>', "unchecked"),
                ('<span class="custom">否</span>', "unchecked"),
        ):
            with self.subTest(value=value):
                branch.set("value", value)
                report = self.check(model, flow_layout=True)
                self.assertEqual("branch_label: ac" in " ".join(report["layoutWarnings"]), verdict == "missing")
                self.assertEqual("ac: branch label visibility" in " ".join(report["unchecked"]), verdict == "unchecked")

        branch.set("value", "%condition%")
        branch.set("placeholders", "1")
        report = self.check(model, flow_layout=True)
        self.assertIn("ac: branch label visibility", " ".join(report["unchecked"]))

    def test_flow_reports_crossing_overlap_and_ambiguous_touch_for_explicit_routes(self):
        cases = [
            ("edge_crossing", ((300, 70), (300, 130), (300, 190))),
            ("edge_crossing", ((250, 180), (350, 80))),
            ("edge_overlap", ((290, 130), (330, 130))),
            ("edge_touch", ((300, 190), (300, 130))),
        ]
        for expected, coordinates in cases:
            with self.subTest(expected=expected, coordinates=coordinates):
                model = diagram()
                add_route(model, "branch", *coordinates)
                report = self.check(model, flow_layout=True)
                self.assertEqual(report["status"], "partial")
                self.assertEqual(report["problems"], [])
                self.assertEqual(len(report["layoutWarnings"]), 1)
                self.assertRegex(report["layoutWarnings"][0], f"^page .+: {expected}: ab .+ branch")
                self.assertNotIn("layoutWarnings", self.check(model))

    def test_flow_shared_endpoint_and_common_terminal_segments_are_clear(self):
        model = diagram(points=())
        model.find("root/mxCell[@id='ab']").set("value", "正常")
        add_vertex(model, "c", 380, 210, 120, 60)
        branch = add_route(model, "branch", (140, 130), (275, 130), (275, 240), (380, 240))
        branch.set("source", "a")
        branch.set("target", "c")
        branch.set("value", "异常")
        branch.set("style", "noEdgeStyle=1;exitX=1;exitY=0.5;entryX=0;entryY=0.5;")
        for point in list(branch.findall("mxGeometry/mxPoint")):
            branch.find("mxGeometry").remove(point)
        add_route(model, "continuation", (475, 295), (475, 345))
        add_route(model, "next", (475, 345), (540, 345))
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

    def test_flow_warns_when_two_distinct_edges_use_an_identical_route(self):
        model = diagram()
        root = model.find("root")
        original = root.find("mxCell[@id='ab']")
        original.set("value", "")
        duplicate = ET.fromstring(ET.tostring(original))
        duplicate.set("id", "duplicate")
        root.append(duplicate)
        self.assertIn("edge_overlap", " ".join(self.check(model, flow_layout=True)["layoutWarnings"]))

    def test_flow_warns_of_a_tight_gap_between_rectangular_nodes(self):
        for gap, should_warn in ((0, True), (15, True), (16, False), (34, False)):
            with self.subTest(gap=gap):
                model = diagram()
                add_vertex(model, "c", 20, 160 + gap, width=120, height=60)
                report = self.check(model, flow_layout=True)
                self.assertEqual(report["problems"], [])
                self.assertEqual(bool(report["layoutWarnings"]), should_warn)
                if should_warn:
                    self.assertIn("node_spacing: a", report["layoutWarnings"][0])

    def test_flow_checks_fixed_diamond_ports_without_guessing_perimeter_projection(self):
        for style in ("rhombus;", "shape=rhombus;"):
            with self.subTest(style=style):
                model = diagram()
                model.find("root/mxCell[@id='a']").set("style", style)
                branch = add_route(model, "branch", (300, 70), (300, 190))
                report = self.check(model, flow_layout=True)
                self.assertIn("edge_crossing", report["layoutWarnings"][0])
                self.assertTrue(any("diamond" in finding for finding in report["unchecked"]))
                edge = model.find("root/mxCell[@id='ab']")
                edge.set("style", edge.get("style").replace("exitY=0.5", "exitY=0.75"))
                self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])
                self.assertIn("projected perimeter port", " ".join(self.check(model, flow_layout=True)["unchecked"]))
                branch.set("style", "edgeStyle=orthogonalEdgeStyle;")
                self.assertIn("automatic route", " ".join(self.check(model, flow_layout=True)["unchecked"]))

    def test_diamond_slope_attachment_is_left_to_image_review(self):
        model = diagram(points=())
        root = model.find("root")
        root.find("mxCell[@id='a']").set("style", "rhombus;")
        edge = root.find("mxCell[@id='ab']")
        edge.set("style", edge.get("style").replace(
            "exitX=1;exitY=0.5;", "exitX=0.75;exitY=0.75;exitPerimeter=0;"))
        add_vertex(model, "c", 20, 235, width=120)
        other = ET.SubElement(root, "mxCell", id="ac", source="a", target="c", edge="1", parent="1", value="异常",
                              style="noEdgeStyle=1;exitX=0.5;exitY=1;entryX=0.5;entryY=0;")
        ET.SubElement(other, "mxGeometry", relative="1")
        report = self.check(model, flow_layout=True)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["layoutWarnings"], [])
        self.assertTrue(any("diamond outline" in warning for warning in report["unchecked"]))
        edge.set("style", edge.get("style").replace("exitX=0.75;exitY=0.75;", "exitX=1;exitY=0.5;"))
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

    def test_declared_straight_route_reports_bends_and_misaligned_nodes(self):
        model = diagram(points=((200, 130), (200, 175), (330, 175), (330, 130)))
        root = model.find("root")
        edge = root.find("mxCell[@id='ab']")
        edge.set("data-flow-route", "straight-horizontal")
        report = self.check(model, flow_layout=True)
        self.assertEqual(report["problems"], [])
        self.assertIn("edge_detour: ab", " ".join(report["layoutWarnings"]))
        self.assertNotIn("route_alignment", " ".join(report["layoutWarnings"]))
        root.find("mxCell[@id='b']/mxGeometry").set("y", "115")
        warning = " ".join(self.check(model, flow_layout=True)["layoutWarnings"])
        self.assertIn("edge_detour: ab", warning)
        self.assertIn("route_alignment: ab", warning)
        root.find("mxCell[@id='b']/mxGeometry").set("y", "100")
        geometry = edge.find("mxGeometry")
        geometry.remove(geometry.find("Array"))
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

    def test_zero_length_connector_is_left_to_image_review(self):
        model = diagram(points=())
        root = model.find("root")
        target = root.find("mxCell[@id='b']")
        target.set("style", "rhombus;")
        bounds = target.find("mxGeometry")
        bounds.set("x", "20")
        bounds.set("y", "177")  # 17 source units between the node and the diamond.
        edge = root.find("mxCell[@id='ab']")
        edge.set("value", "")
        edge.set("style", "noEdgeStyle=1;exitX=0.5;exitY=1;entryX=0.5;entryY=0;")
        self.assertEqual(self.check(model, flow_layout=True)["layoutWarnings"], [])

        bounds.set("y", "160")  # Zero length must stay explicitly unchecked.
        report = self.check(model, flow_layout=True)
        self.assertIn("zero-length route", " ".join(report["unchecked"]))

    def test_inline_condition_on_bend_and_offset_remain_supported(self):
        model = diagram(points=((260, 130), (260, 220), (380, 220)))
        root = model.find("root")
        root.find("mxCell[@id='b']/mxGeometry").set("y", "190")
        edge = root.find("mxCell[@id='ab']")
        edge.set("value", "等待入账成功")
        edge.set("style", edge.get("style") + "labelBackgroundColor=#FFFFFF;")
        edge.find("mxGeometry").set("x", "-0.29")
        report = self.check(model, flow_layout=True)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["layoutWarnings"], [])
        edge.find("mxGeometry").set("y", "30")
        self.assertTrue(any("noncentral edge label" in warning
                            for warning in self.check(model, flow_layout=True)["unchecked"]))

    def test_hidden_layer_is_excluded_and_visible_edges_require_review(self):
        model = diagram()
        root = model.find("root")
        layer = ET.SubElement(root, "mxCell", id="draft", parent="0", visible="0")
        add_vertex(model, "duplicate", 20, 100, 120, 60, "入口").set("parent", "draft")
        self.assertEqual(self.check(model)["status"], "pass")
        layer.set("visible", "1")
        self.assertIn("label_overlap", " ".join(self.check(model)["problems"]))
        layer.set("visible", "0")
        root.find("mxCell[@id='ab']").set("target", "duplicate")
        self.assertIn("hidden terminal", " ".join(self.check(model)["unchecked"]))
        root.find("mxCell[@id='1']").set("visible", "0")
        report = self.check(model)
        self.assertEqual(report["status"], "fail")
        self.assertIn("no visible", " ".join(report["problems"]))

    def test_visible_external_shape_assets_are_reported_for_export_review(self):
        model = diagram()
        external = add_vertex(model, "external", 30, 250)
        external.set("style", "shape=image;image=https://example.invalid/icon.svg;")
        embedded = add_vertex(model, "embedded", 140, 250)
        embedded.set("style", "shape=image;image=data:image/png;base64,AAAA;")
        report = self.check(model)
        self.assertEqual(report["status"], "partial")
        asset_checks = [finding for finding in report["unchecked"] if "external image" in finding]
        self.assertEqual(len(asset_checks), 1, report)
        self.assertIn("external:", asset_checks[0])
        self.assertNotIn("example.invalid", asset_checks[0])
        external.set("visible", "0")
        self.assertNotIn("external image", " ".join(self.check(model)["unchecked"]))

    def test_hidden_label_does_not_participate_in_fit_or_collision_checks(self):
        model = diagram(label="超长标签" * 50)
        node = model.find("root/mxCell[@id='a']")
        visible_style = node.get("style")
        self.assertEqual(self.check(model)["status"], "fail")
        for style in ("noLabel=1;", "textOpacity=0;"):
            node.set("style", visible_style + style)
            self.assertEqual(self.check(model)["status"], "pass")

    def test_flow_layout_checks_unlabeled_sibling_nodes_without_rejecting_freeform(self):
        from drawio_quality import check_drawio_quality

        model = ET.fromstring('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/></root></mxGraphModel>')
        add_vertex(model, "a", 20, 20)
        other = add_vertex(model, "b", 21, 20)
        freeform = self.check(model)
        self.assertNotEqual(freeform["status"], "fail")
        self.assertIn("node_overlap", " ".join(freeform["unchecked"]))
        strict = check_drawio_quality(ET.tostring(model), flow_layout=True)
        self.assertIn("node_overlap", " ".join(strict["problems"]))
        other.find("mxGeometry").set("x", "70")
        touching = self.check(model, flow_layout=True)
        self.assertEqual(touching["problems"], [])
        self.assertIn("node_spacing", " ".join(touching["layoutWarnings"]))

    def test_deep_groups_and_wide_sibling_sets_do_not_crash(self):
        model = ET.fromstring('<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/></root></mxGraphModel>')
        parent = "1"
        for index in range(1100):
            child = add_vertex(model, f"group{index}", 0, 0)
            child.set("style", "container=1;")
            child.set("parent", parent)
            parent = child.get("id")
        for index in range(1500):
            add_vertex(model, f"node{index}", index * 55, 0).set("parent", parent)
        self.assertEqual(self.check(model)["status"], "pass")

    def test_valid_chinese_polyline_and_boundary_contact(self):
        model = diagram()
        add_vertex(model, "touch", 180, 130, height=20)
        report = self.check(model)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["textMeasurement"], "estimated")
        self.assertEqual(report["visualReview"], "required")

    def test_edge_crosses_unrelated_node(self):
        model = diagram()
        add_vertex(model, "blocker", 180, 105)
        self.assertTrue(any("ab" in p and "blocker" in p and "edge_node" in p
                            for p in self.check(model)["problems"]))

    def test_edge_label_collides_with_another_label(self):
        model = diagram()
        add_vertex(model, "caption", 230, 118, width=60, height=24, value="说明文字")
        self.assertTrue(any("label_overlap" in p and "ab" in p and "caption" in p
                            for p in self.check(model)["problems"]))

    def test_edge_label_overlaps_node_even_when_route_clears_it(self):
        model = diagram()
        add_vertex(model, "nearby", 250, 131, width=40, height=40)
        self.assertTrue(any("label_node" in p and "ab" in p and "nearby" in p
                            for p in self.check(model)["problems"]))

    def test_page_guides_are_not_export_bounds(self):
        report = self.check(diagram(points=((250, -20),)))
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "partial")
        self.assertTrue(any("ab" in p for p in report["unchecked"]))
        model = diagram()
        add_vertex(model, "next_page", 650, 100)
        self.assertEqual(self.check(model)["problems"], [])

    def test_label_crossed_by_unrelated_edge(self):
        model = diagram()
        caption = add_vertex(model, "caption", 180, 115, width=80, height=30, value="说明")
        caption.set("style", "fillColor=none;strokeColor=none;fontSize=12;")
        self.assertTrue(any("label_edge" in p and "caption" in p for p in self.check(model)["problems"]))

    def test_native_text_style_does_not_create_an_invisible_box_obstacle(self):
        model = diagram()
        caption = add_vertex(model, "caption", 180, 90, width=120, height=60, value="注")
        caption.set("style", "text;html=0;align=left;verticalAlign=top;fontSize=12;")
        self.assertEqual(self.check(model)["problems"], [])

    def test_generated_landscape_checks_its_explicit_routes(self):
        from architecture_landscape import render_landscape
        from drawio_quality import check_drawio_quality
        ir = {"title": "服务架构", "scope": {"system": "订单", "container": "订单服务"},
              "elements": [{"id": "a", "type": "service", "name": "服务", "description": "处理订单"},
                           {"id": "b", "type": "database", "name": "数据库", "description": "保存订单"}],
              "relations": [{"from": "a", "to": "b", "kind": "dependency", "label": "保存"}]}
        for kind, expected in (("external_system", "pass"), ("database", "partial")):
            with self.subTest(kind=kind):
                ir["elements"][1]["type"] = kind
                report = check_drawio_quality(render_landscape(ir))
                self.assertEqual(report["problems"], [])
                self.assertEqual(report["status"], expected)

    def test_c4_background_bands_are_not_business_obstacles(self):
        from diagram_profiles import render_view
        from drawio_quality import check_drawio_quality
        ir = {"profile": "c4-context", "title": "C4", "scope": {"system": "Demo"},
              "elements": [{"id": "a", "type": "person", "name": "User", "description": "Caller"},
                           {"id": "b", "type": "software_system", "name": "Orders", "description": "Process"}],
              "relations": [{"from": "a", "to": "b", "label": "Calls"}]}
        self.assertEqual(check_drawio_quality(render_view(ir, "drawio"))["problems"], [])

    def test_swimlane_header_is_partial_instead_of_a_node_obstacle(self):
        model = diagram()
        lane = add_vertex(model, "lane", 10, 80, width=550, height=120, value="泳道标题")
        lane.set("style", "swimlane;html=0;")
        report = self.check(model)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "partial")

    def test_sequence_lifelines_do_not_block_message_labels(self):
        from diagram_profiles import render_view
        from drawio_quality import check_drawio_quality
        ir = {"profile": "uml-sequence", "title": "Sequence",
              "elements": [{"id": ident, "name": ident.upper()} for ident in ("a", "b", "c")],
              "relations": [{"from": "a", "to": "c", "order": 1, "kind": "call", "label": "Request"}]}
        report = check_drawio_quality(render_view(ir, "drawio"))
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "partial")

    def test_text_clipping_and_explicit_line_breaks(self):
        model = diagram("必须完整显示的跨区域订单一致性校验服务名称" * 3)
        self.assertTrue(any("text_fit" in p and "a" in p for p in self.check(model)["problems"]))
        model = diagram("第一行\n第二行")
        self.assertEqual(self.check(model)["problems"], [])

    def test_html_font_size_is_checked_without_discarding_text(self):
        model = diagram()
        cell = model.find("root/mxCell[@id='a']")
        cell.set("style", "html=1;whiteSpace=wrap;spacing=8;")
        cell.set("value", '<div style="font-size:60px">完整中文标题</div>')
        self.assertTrue(any("text_fit" in p and "a" in p for p in self.check(model)["problems"]))

    def test_rich_html_is_not_claimed_fully_measured(self):
        model = diagram()
        cell = model.find("root/mxCell[@id='a']")
        cell.set("style", "html=1;")
        cell.set("value", '<img src="icon.png" width="200">入口')
        self.assertEqual(self.check(model)["status"], "partial")

    def test_html_source_indentation_does_not_create_visible_lines(self):
        model = diagram()
        cell = model.find("root/mxCell[@id='a']")
        cell.set("style", cell.get("style") + "html=1;")
        cell.set("value", '<div>\n    <span>入口</span>\n</div>')
        cell.find("mxGeometry").set("height", "36")
        self.assertEqual(self.check(model)["problems"], [])

    def test_explicit_blank_lines_contribute_to_text_height(self):
        for value, html in (("A\n\n\nB", "0"), ("A<br/><br/><br/>B", "1")):
            with self.subTest(value=value):
                model = diagram(value)
                cell = model.find("root/mxCell[@id='a']")
                cell.set("style", cell.get("style") + "html=" + html + ";")
                self.assertTrue(any("text_fit" in p for p in self.check(model)["problems"]))

    def test_unhandled_html_layout_does_not_produce_fabricated_collisions(self):
        for value in ('<div style="display:none">' + "长文" * 100 + '</div>入口',
                      '<div style="font-size:2em">入口</div>',
                      '<div style="padding:80px">入口</div>'):
            with self.subTest(value=value):
                model = diagram()
                cell = model.find("root/mxCell[@id='a']")
                cell.set("style", cell.get("style") + "html=1;")
                cell.set("value", value)
                report = self.check(model)
                self.assertEqual(report["problems"], [])
                self.assertEqual(report["status"], "partial")

    def test_external_label_is_not_checked_at_its_old_center(self):
        model = diagram()
        caption = add_vertex(model, "caption", 230, 118, width=60, height=24, value="说明")
        caption.set("style", "fillColor=none;strokeColor=none;labelPosition=left;")
        report = self.check(model)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "partial")

    def test_rotated_or_relative_terminal_is_partial_instead_of_wrong_route(self):
        for relative in (False, True):
            with self.subTest(relative=relative):
                model = diagram()
                cell = model.find("root/mxCell[@id='a']")
                if relative:
                    cell.find("mxGeometry").set("relative", "1")
                else:
                    cell.set("style", cell.get("style") + "rotation=90;")
                    add_vertex(model, "blocker", 180, 105)
                report = self.check(model)
                self.assertEqual(report["problems"], [])
                self.assertEqual(report["status"], "partial")

    def test_endpoint_offsets_are_not_silently_ignored(self):
        model = diagram()
        edge = model.find("root/mxCell[@id='ab']")
        edge.set("style", edge.get("style") + "exitDy=80;")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_perimeter_projection_is_not_mistaken_for_a_fixed_port(self):
        model = diagram()
        edge = model.find("root/mxCell[@id='ab']")
        edge.set("style", edge.get("style") + "exitX=0.5;exitY=0.5;")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_degenerate_route_is_not_claimed_fully_checked(self):
        model = diagram(points=())
        edge = model.find("root/mxCell[@id='ab']")
        edge.set("target", "a")
        edge.set("style", "noEdgeStyle=1;exitX=1;exitY=0.5;entryX=1;entryY=0.5;")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_empty_html_style_attribute_does_not_crash(self):
        model = diagram()
        cell = model.find("root/mxCell[@id='a']")
        cell.set("style", cell.get("style") + "html=1;")
        cell.set("value", '<div style>入口</div>')
        self.assertEqual(self.check(model)["problems"], [])

    def test_shifted_vertex_and_edge_labels_are_not_checked_at_old_positions(self):
        for target in ("vertex", "edge"):
            with self.subTest(target=target):
                model = diagram()
                if target == "vertex":
                    cell = add_vertex(model, "caption", 230, 118, width=60, height=24, value="说明")
                    cell.set("style", "fillColor=none;strokeColor=none;")
                    ET.SubElement(cell.find("mxGeometry"), "mxPoint", {"as": "offset", "x": "0", "y": "100"})
                else:
                    cell = model.find("root/mxCell[@id='ab']")
                    cell.set("style", cell.get("style") + "textRotation=90;")
                    add_vertex(model, "caption", 250, 131, width=40, height=40, value="说明")
                report = self.check(model)
                self.assertEqual(report["problems"], [])
                self.assertEqual(report["status"], "partial")

    def test_unsupported_shape_or_named_style_is_not_a_rectangular_obstacle(self):
        for style in ("ellipse;", "shape=triangle;", "customPreset;"):
            with self.subTest(style=style):
                model = diagram()
                cell = add_vertex(model, "shape", 180, 105)
                cell.set("style", style)
                report = self.check(model)
                self.assertEqual(report["problems"], [])
                self.assertEqual(report["status"], "partial")

    def test_zero_width_line_and_visible_overflow_are_not_invalid_cards(self):
        model = diagram()
        add_vertex(model, "line", 550, 100, width=0)
        self.assertEqual(self.check(model)["problems"], [])
        self.assertEqual(self.check(model)["status"], "partial")
        model = diagram("长文" * 100)
        cell = model.find("root/mxCell[@id='a']")
        cell.set("style", cell.get("style") + "overflow=visible;")
        self.assertEqual(self.check(model)["problems"], [])
        self.assertEqual(self.check(model)["status"], "partial")

    def test_duplicate_ids_cannot_hide_a_clipped_label(self):
        model = diagram("长文" * 100)
        add_vertex(model, "a", 20, 100, width=120, height=60, value="入口")
        self.assertEqual(self.check(model)["status"], "fail")

    def test_object_wrapper_label_is_not_silently_ignored(self):
        model = diagram()
        root = model.find("root")
        cell = root.find("mxCell[@id='a']")
        root.remove(cell)
        cell.attrib.pop("id")
        cell.attrib.pop("value")
        root.remove(root.find("mxCell[@id='ab']"))
        ET.SubElement(root, "object", id="a", label="长文" * 100).append(cell)
        self.assertNotEqual(self.check(model)["status"], "pass")

    def test_unmarked_parent_role_and_label_placeholders_are_partial(self):
        model = diagram()
        add_vertex(model, "group", 150, 90, width=180, height=100)
        child = add_vertex(model, "child", 5, 5, width=30, height=30)
        child.set("parent", "group")
        self.assertEqual(self.check(model)["status"], "partial")
        model = diagram("%description%")
        model.find("root/mxCell[@id='a']").set("style", "placeholders=1;")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_auto_route_is_not_claimed_checked(self):
        model = diagram(edge_style="edgeStyle=orthogonalEdgeStyle;")
        report = self.check(model)
        self.assertEqual(report["status"], "partial")
        self.assertTrue(any("ab" in p for p in report["unchecked"]))

    def test_noncentral_edge_label_is_not_claimed_checked(self):
        model = diagram()
        model.find("root/mxCell[@id='ab']/mxGeometry").set("x", "0.5")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_native_concept_and_partial_routes_use_existing_engine(self):
        from render_native_diagram import main
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "concept.drawio"
            for style, expected in (("noEdgeStyle=1;", "pass"),
                                    ("edgeStyle=orthogonalEdgeStyle;", "partial")):
                with self.subTest(style=style):
                    source.write_text(ET.tostring(diagram(edge_style=style), encoding="unicode"))
                    with patch("render_native_diagram.find_engine", return_value="fixture-drawio"), \
                            patch("render_native_diagram._check_diagram", return_value=None) as renderer, \
                            contextlib.redirect_stdout(io.StringIO()) as stdout:
                        code = main(["--engine", "drawio", "--input", str(source), "--output", str(root / "out")])
                    report = json.loads(stdout.getvalue())
                    self.assertEqual(code, 0)
                    self.assertTrue(report["valid"])
                    self.assertEqual(report["sourceEvidence"], "not_checked")
                    self.assertEqual(report["drawioQuality"]["status"], expected)
                    self.assertEqual(report["drawioQuality"]["visualReview"], "required")
                    renderer.assert_called_once()

    def test_native_flow_receipt_includes_connector_warnings(self):
        from render_native_diagram import main

        model = diagram(points=())
        root = model.find("root")
        add_vertex(model, "c", 380, 255, 120, 60)
        curve = ET.SubElement(root, "mxCell", id="ac", source="a", target="c", edge="1", parent="1",
                              style="edgeStyle=orthogonalEdgeStyle;curved=1;")
        ET.SubElement(curve, "mxGeometry", relative="1")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "concept.drawio"
            source.write_bytes(ET.tostring(model))
            with patch("render_native_diagram.find_engine", return_value="fixture-drawio"), \
                    patch("render_native_diagram._check_diagram", return_value=None), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout:
                code = main(["--engine", "drawio", "--input", str(source), "--output", directory, "--flow-layout"])
        self.assertEqual(code, 0)
        quality = json.loads(stdout.getvalue())["drawioQuality"]
        self.assertEqual(quality["status"], "partial")
        self.assertEqual({warning.split(": ")[1] for warning in quality["layoutWarnings"]},
                         {"edge_mixed_routing", "branch_label"})
        self.assertEqual(quality["visualReview"], "required")

    def test_nested_parent_coordinates_are_resolved(self):
        model = diagram()
        group = add_vertex(model, "group", 170, 90, width=100, height=100)
        group.set("style", "container=1;")
        child = add_vertex(model, "child", 10, 15)
        child.set("parent", "group")
        self.assertTrue(any("edge_node" in p and "child" in p for p in self.check(model)["problems"]))

    def test_nested_edge_coordinates_are_not_treated_as_page_coordinates(self):
        model = diagram()
        group = add_vertex(model, "group", 10, 10, width=550, height=300)
        group.set("style", "container=1;")
        model.find("root/mxCell[@id='ab']").set("parent", "group")
        self.assertEqual(self.check(model)["status"], "partial")

    def test_relative_native_label_is_partial_instead_of_invalid(self):
        model = diagram()
        child = add_vertex(model, "edge_label", 0, 0, width=60, height=20, value="附加标签")
        child.set("parent", "ab")
        child.find("mxGeometry").set("relative", "1")
        report = self.check(model)
        self.assertEqual(report["problems"], [])
        self.assertEqual(report["status"], "partial")

    def test_relative_child_label_does_not_turn_node_into_a_container(self):
        model = diagram()
        add_vertex(model, "blocker", 180, 105)
        child = add_vertex(model, "child_label", 0, 0, width=40, height=20, value="标签")
        child.set("parent", "blocker")
        child.find("mxGeometry").set("relative", "1")
        self.assertTrue(any("edge_node" in p and "blocker" in p for p in self.check(model)["problems"]))

    def test_mixed_compressed_and_uncompressed_pages_are_partial(self):
        document = ET.Element("mxfile")
        ET.SubElement(document, "diagram", name="good").append(diagram())
        ET.SubElement(document, "diagram", name="compressed").text = "compressed"
        self.assertEqual(self.check(document)["status"], "partial")

    def test_wrapped_placeholder_labels_are_reported_for_visual_review(self):
        model = diagram()
        root = model.find("root")
        node = root.find("mxCell[@id='a']")
        root.remove(node)
        del node.attrib["id"]
        wrapper = ET.SubElement(root, "UserObject", id="a", label="%labelText%", placeholders="1")
        wrapper.append(node)
        report = self.check(model)
        self.assertTrue(any("a: " in item and "substituted label" in item for item in report["unchecked"]))

    def test_malformed_geometry_is_a_structured_failure(self):
        for value in ("NaN", "inf", "bad", "-5"):
            with self.subTest(value=value):
                model = diagram()
                model.find("root/mxCell[@id='a']/mxGeometry").set("width", value)
                self.assertEqual(self.check(model)["status"], "fail")

    def test_model_rejects_unresolved_references_before_checking_geometry(self):
        for ident, attribute in (("a", "parent"), ("ab", "target")):
            with self.subTest(attribute=attribute):
                model = diagram(edge_style="edgeStyle=orthogonalEdgeStyle;")
                model.find(f"root/mxCell[@id='{ident}']").set(attribute, "missing")
                report = self.check(model)
                self.assertEqual(report["status"], "fail", report)
                self.assertIn(f"{ident}: {attribute} references missing cell missing", " ".join(report["problems"]))

    def test_compressed_or_empty_input_is_not_a_false_pass(self):
        from drawio_quality import check_drawio_quality
        for source in ("<mxfile><diagram>compressed</diagram></mxfile>", "<mxGraphModel/>",
                       '<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/></root></mxGraphModel>'):
            self.assertNotEqual(check_drawio_quality(source)["status"], "pass")

    def test_each_page_is_checked(self):
        document = ET.Element("mxfile")
        for name, model in (("good", diagram()), ("bad", diagram("长文字" * 100))):
            ET.SubElement(document, "diagram", name=name).append(model)
        self.assertTrue(any("bad" in p and "text_fit" in p for p in self.check(document)["problems"]))

    def test_native_failure_prevents_renderer_and_keeps_existing_output(self):
        from render_native_diagram import main
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.drawio"
            source.write_text(ET.tostring(diagram("长文字" * 100), encoding="unicode"))
            output = root / "out"
            output.mkdir()
            previous = output / "diagram.drawio.png"
            previous.write_bytes(b"previous")
            with patch("render_native_diagram.find_engine") as engine, contextlib.redirect_stdout(io.StringIO()) as stdout:
                code = main(["--engine", "drawio", "--input", str(source), "--output", str(output)])
            self.assertEqual(code, 1)
            engine.assert_not_called()
            self.assertFalse(json.loads(stdout.getvalue())["valid"])
            self.assertEqual(previous.read_bytes(), b"previous")

    def test_generated_failure_prevents_renderer(self):
        from generate_architecture import main
        from test_architecture_delivery import ArchitectureDeliveryTest
        fixture = ArchitectureDeliveryTest()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        _, _, source = fixture._fixture()
        bad = ET.tostring(diagram("长文字" * 100), encoding="unicode")
        with patch("generate_architecture.render_view", return_value=bad), \
                patch("generate_architecture.find_engine") as engine, \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            code = main(["render", "--source", str(fixture.root), "--ir", str(source),
                         "--output", str(fixture.root / "out"), "--format", "drawio"])
        self.assertEqual(code, 1)
        engine.assert_not_called()
        self.assertEqual(json.loads(stdout.getvalue())["drawioQuality"]["status"], "fail")


if __name__ == "__main__":
    unittest.main()
