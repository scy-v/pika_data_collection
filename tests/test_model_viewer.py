from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree.ElementTree import fromstring

from pika_data_collection.visualization.model_viewer import custom_model


class LocalModel(TestCase):
    def test_local_assets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            mesh = root / "mesh.stl"
            mesh.touch()
            file = root / "test.urdf"
            for uri in ("mesh.stl", str(mesh), mesh.as_uri(), "package://example/mesh.stl"):
                file.write_text(f'<robot name="demo"><link name="base"><visual><geometry>'
                                f'<mesh filename="{uri}"/></geometry></visual></link></robot>')
                xml, resources = custom_model(file, {"example": root})
                asset = fromstring(xml).find(".//mesh").get("filename")
                self.assertEqual(resources, {"/custom/" + asset: mesh})

    def test_missing_mesh(self):
        with TemporaryDirectory() as directory:
            file = Path(directory) / "test.urdf"
            file.write_text('<robot><link name="base"><visual><geometry><mesh filename="missing.stl"/>'
                            '</geometry></visual></link></robot>')
            with self.assertRaisesRegex(ValueError, "missing.stl"):
                custom_model(file, {})
