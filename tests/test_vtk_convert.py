"""Tests of solsticepy.vtk_convert (VTK -> CSV/PNG without ParaView).

data/solmaps_tube.vtk and data/solmaps_flat.vtk were made by Solstice 0.9.1 and
solmaps from data/solmaps_scene.yaml and data/solmaps_rcv.yaml:

  solstice -D0,80 -n 500000 -R solmaps_rcv.yaml -fo simul solmaps_scene.yaml
  solmaps simul

solppraw gives, for this run: tube Front incoming flux 10814 W, flat Back
incoming flux 20523.9 W.
"""

import os
import shutil
import tempfile
import unittest

import numpy as np

from solsticepy import vtk_convert as vc

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


def write_vtk(path, points, tris, fields, style='field'):
	"""Write an ASCII VTK file; fields: name -> (n_cells x ncomp) array."""
	with open(path, 'w') as f:
		f.write('# vtk DataFile Version 2.0\ntest\nASCII\nDATASET POLYDATA\n')
		f.write('POINTS %d double\n' % len(points))
		for p in points:
			f.write('%.17g %.17g %.17g\n' % tuple(p))
		f.write('POLYGONS %d %d\n' % (len(tris), 4 * len(tris)))
		for t in tris:
			f.write('3 %d %d %d\n' % tuple(t))
		f.write('CELL_DATA %d\n' % len(tris))
		if style == 'field':
			f.write('FIELD PrimaryData %d\n' % len(fields))
			for name, v in fields.items():
				f.write('%s %d %d double\n' % (name, v.shape[1], len(v)))
				for row in v:
					f.write(' '.join('%.17g' % x for x in row) + '\n')
		else:
			for name, v in fields.items():
				f.write('SCALARS %s double %d\nLOOKUP_TABLE default\n' % (name, v.shape[1]))
				for row in v:
					f.write(' '.join('%.17g' % x for x in row) + '\n')


def cylinder_mesh(r, h, ns, nh, axis='z', centre=(0., 0., 0.)):
	"""Open cylinder, normals pointing outwards."""
	pts = []
	for j in range(nh + 1):
		for i in range(ns):
			t = 2 * np.pi * i / ns
			pts.append((r * np.cos(t), r * np.sin(t), -h / 2. + h * j / nh))
	tris = []
	for j in range(nh):
		for i in range(ns):
			a = j * ns + i
			b = j * ns + (i + 1) % ns
			c = a + ns
			d = b + ns
			tris += [(a, b, d), (a, d, c)]
	pts = np.array(pts)
	if axis == 'x':
		pts = pts[:, [2, 0, 1]]
	elif axis == 'y':
		pts = pts[:, [1, 2, 0]]
	return pts + np.array(centre), np.array(tris)


class TestRealSolmaps(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.mkdtemp()

	def tearDown(self):
		shutil.rmtree(self.tmp)

	def test_read(self):
		m = vc.read_vtk_mesh(os.path.join(DATA, 'solmaps_tube.vtk'))
		self.assertEqual(len(m.points), 626)
		self.assertEqual(len(m.triangles), 1248)
		self.assertEqual(list(m.cell_data.keys()), ['Front_faces_Incoming_flux', 'Front_faces_Absorbed_flux',
			'Back_faces_Incoming_flux', 'Back_faces_Absorbed_flux'])
		self.assertEqual(m.cell_data['Front_faces_Incoming_flux'].shape, (1248, 2))

	def test_integral_matches_solppraw(self):
		for fn, field, total in (('solmaps_tube.vtk', 'Front_faces_Incoming_flux', 10814.),
				('solmaps_flat.vtk', 'Back_faces_Incoming_flux', 20523.9)):
			m = vc.read_vtk_mesh(os.path.join(DATA, fn))
			power = (vc.field_values(m, field) * m.areas()).sum()
			self.assertAlmostEqual(power / total, 1., places=4)

	def test_shapes(self):
		m = vc.read_vtk_mesh(os.path.join(DATA, 'solmaps_tube.vtk'))
		kind, axis = vc.detect_shape(m)
		self.assertEqual(kind, 'cylinder')
		self.assertAlmostEqual(abs(axis[1]), 1., places=6)
		m = vc.read_vtk_mesh(os.path.join(DATA, 'solmaps_flat.vtk'))
		kind, normal = vc.detect_shape(m)
		self.assertEqual(kind, 'plane')
		self.assertAlmostEqual(abs(normal[2]), 1., places=6)

	def test_convert_cylinder_with_caps(self):
		fn = os.path.join(DATA, 'solmaps_tube.vtk')
		out = vc.convert_vtk(fn, outdir=self.tmp, fields=['Front_faces_Incoming_flux'], grid=(48, 12),
			verbose=False)
		names = sorted(os.path.basename(f) for f in out)
		self.assertEqual(names, ['solmaps_tube_Front_faces_Incoming_flux.png',
			'solmaps_tube_Front_faces_Incoming_flux_grid.csv', 'solmaps_tube_cells.csv', 'solmaps_tube_summary.csv'])
		cells = np.genfromtxt(os.path.join(self.tmp, 'solmaps_tube_cells.csv'), delimiter=',', names=True,
			skip_header=1)
		# wall unrolled to 2 pi R, caps out of the wall
		wall = cells['part'] == 0
		self.assertGreater(np.sum(~wall), 0)
		self.assertAlmostEqual(cells['u'][wall].max() - cells['u'][wall].min(), 2 * np.pi * 1.5, delta=0.25)
		self.assertTrue(np.all(np.abs(cells['v'][wall]) <= 2.))
		self.assertTrue(np.all(np.abs(cells['v'][~wall]) > 2.))
		# the flux-weighted direction is at the middle of the map
		f = cells['Front_faces_Incoming_flux'] * cells['area']
		self.assertLess(abs((f * cells['u']).sum() / f.sum()), 0.1)
		grid = np.genfromtxt(os.path.join(self.tmp, 'solmaps_tube_Front_faces_Incoming_flux_grid.csv'),
			delimiter=',', skip_header=2)
		self.assertEqual(grid.shape, (12, 49))
		self.assertFalse(np.isnan(grid[:, 1:]).any())
		# a grid of the wall integrates to about the same power
		du = 2 * np.pi * 1.5 / 48
		dv = 4. / 12
		self.assertAlmostEqual(np.sum(grid[:, 1:]) * du * dv / 10814., 1., delta=0.03)

	def test_main(self):
		status = vc.main([os.path.join(DATA, 'solmaps_flat.vtk'), '-o', self.tmp, '--with-se', '-q',
			'--grid', '10x12'])
		self.assertEqual(status, 0)
		files = sorted(os.listdir(self.tmp))
		self.assertIn('solmaps_flat_Back_faces_Incoming_flux_SE.png', files)
		self.assertIn('solmaps_flat_Back_faces_Absorbed_flux_grid.csv', files)
		# all-zero fields are not plotted by default
		self.assertNotIn('solmaps_flat_Front_faces_Incoming_flux.png', files)
		self.assertEqual(vc.main([os.path.join(DATA, 'solmaps_flat.vtk'), '-o', self.tmp, '-q',
			'-p', 'cylinder']), 1)


class TestSynthetic(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.mkdtemp()

	def tearDown(self):
		shutil.rmtree(self.tmp)

	def test_field_style_and_missing_maps(self):
		# solpp receivers.vtk style: FIELD arrays, -1 where a receiver has no map
		pts = np.array([[0., 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
		tris = np.array([[0, 1, 2], [0, 2, 3]])
		fields = {'FRONT_INCOMING_map': np.array([[5., .5], [-1, -1]]), 'FRONT_in.flux': np.array([[7., 1], [7, 1]])}
		fn = os.path.join(self.tmp, 'receivers.vtk')
		write_vtk(fn, pts, tris, fields)
		m = vc.read_vtk_mesh(fn)
		v = vc.field_values(m, 'FRONT_INCOMING_map')
		self.assertEqual(v[0], 5.)
		self.assertTrue(np.isnan(v[1]))
		self.assertEqual(vc.field_values(m, 'FRONT_INCOMING_map', se=True)[0], .5)
		vc.convert_vtk(fn, outdir=self.tmp, verbose=False)
		with open(os.path.join(self.tmp, 'receivers_summary.csv')) as f:
			rows = [line.strip().split(',') for line in f][1:]
		row = [r for r in rows if r[0] == 'FRONT_INCOMING_map'][0]
		self.assertAlmostEqual(float(row[4]), 2.5)  # 5 W/m2 x 0.5 m2, missing half ignored

	def test_vertical_plane_keeps_up(self):
		# plane x = 2 facing +x; v must follow +z
		pts = np.array([[2., 0, 0], [2, 3, 0], [2, 3, 1], [2, 0, 1]])
		tris = np.array([[0, 1, 2], [0, 2, 3]])
		fn = os.path.join(self.tmp, 'wall.vtk')
		write_vtk(fn, pts, tris, {'flux': np.array([[1.], [2.]])}, style='scalars')
		m = vc.read_vtk_mesh(fn)
		p = vc.project(m)
		self.assertEqual(p.kind, 'plane')
		vz = p.tri_uv[:, :, 1]
		z = m.points[m.triangles][:, :, 2]
		self.assertTrue(np.allclose(vz - vz.mean(), z - z.mean()))
		uc, vcen, g = vc.grid_sample(p.tri_uv, np.array([1., 2.]), 30, 10)
		self.assertFalse(np.isnan(g).any())
		self.assertEqual(set(np.unique(g)), set([1., 2.]))

	def test_cylinder_seam_and_hot_spot(self):
		r, h = 2., 6.
		for axis in ('z', 'x'):
			pts, tris = cylinder_mesh(r, h, 40, 6, axis=axis, centre=(10., -3., 50.))
			m0 = vc.VTKMesh(pts, tris, np.arange(len(tris)), len(tris), {})
			c = m0.centroids() - np.array([10., -3., 50.])
			# hot spot facing -y
			flux = np.maximum(0., -c[:, 1] / np.linalg.norm(c[:, :2] if axis == 'z' else c[:, [1, 2]], axis=1)) * 100
			fn = os.path.join(self.tmp, 'cyl_%s.vtk' % axis)
			write_vtk(fn, pts, tris, {'Front_faces_Incoming_flux': np.column_stack([flux, flux * 0.01])},
				style='scalars')
			m = vc.read_vtk_mesh(fn)
			p = vc.project(m, weights=vc.field_values(m, 'Front_faces_Incoming_flux'))
			self.assertEqual(p.kind, 'cylinder')
			self.assertFalse((p.part != 0).any())  # open cylinder: no caps
			span = p.tri_uv[:, :, 0].max() - p.tri_uv[:, :, 0].min()
			self.assertAlmostEqual(span, 2 * np.pi * r, delta=1e-6)
			# no triangle is stretched across the map
			width = p.tri_uv[:, :, 0].max(axis=1) - p.tri_uv[:, :, 0].min(axis=1)
			self.assertLess(width.max(), 2 * np.pi * r / 40 * 1.01)
			# hot spot in the middle, height centred on the cylinder
			hot = np.argmax(flux)
			self.assertLess(abs(p.cell_uv[hot, 0]), 2 * np.pi * r / 40)
			self.assertAlmostEqual(p.tri_uv[:, :, 1].min(), -h / 2.)
			self.assertAlmostEqual(p.tri_uv[:, :, 1].max(), h / 2.)

	def test_heliostat_field_falls_back(self):
		# two tilted mirrors: neither a plane nor a cylinder
		pts = np.array([[0., 0, 0], [1, 0, 0], [0, 1, .5], [5, 0, 0], [6, 0, .5], [5, 1, 0]])
		tris = np.array([[0, 1, 2], [3, 4, 5]])
		fn = os.path.join(self.tmp, 'primaries.vtk')
		write_vtk(fn, pts, tris, {'cos_factor': np.array([[.9, 0], [.8, 0]])})
		m = vc.read_vtk_mesh(fn)
		self.assertEqual(vc.project(m).kind, '3d')
		self.assertEqual(vc.project(m, 'xy').kind, 'xy')
		out = vc.convert_vtk(fn, outdir=self.tmp, projection='xy', grid=(5, 5), verbose=False)
		self.assertTrue(any(f.endswith('cos_factor_grid.csv') for f in out))
		out = vc.convert_vtk(fn, outdir=self.tmp, verbose=False)
		self.assertTrue(any(f.endswith('cos_factor.png') for f in out))

	def test_errors(self):
		fn = os.path.join(self.tmp, 'bin.vtk')
		with open(fn, 'w') as f:
			f.write('# vtk DataFile Version 2.0\nx\nBINARY\nDATASET POLYDATA\n')
		self.assertRaises(ValueError, vc.read_vtk_mesh, fn)


if __name__ == '__main__':
	unittest.main()
