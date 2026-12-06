#! /usr/bin/env python
"""Convert Solstice VTK result files to CSV tables and PNG flux maps.

This works without ParaView. It reads the ASCII "legacy" VTK files written by the
Solstice post-processing tools:

  * ``solmaps``: ``<azimuth>-<elevation>-<receiver>.vtk``, the flux map of one
    receiver (fields stored as ``SCALARS``)
  * ``solpp``: ``receivers.vtk`` and ``primaries.vtk`` (fields stored as ``FIELD``)
  * ``solsticepy.gen_vtk.gen_vtk`` files

For each input file it writes, in the output folder:

  * ``<name>_cells.csv``: one row per triangle, with its centroid, area, normal,
    2D map coordinates and every cell field. A 2-component Solstice field holds
    the Monte-Carlo estimate and its standard error: it gives two columns,
    ``<field>`` and ``<field>_SE``.
  * ``<name>_summary.csv``: per field, the minimum, maximum, area-weighted mean
    and the integral sum(value x area). The flux values in the receiver maps are
    flux densities in W/m2, so this integral is the power on the receiver in W
    (it matches the "Flux" figures of ``solppraw``).
  * ``<name>_<field>.png``: a map of each field.
  * ``<name>_<field>_grid.csv`` (with ``--grid``): the field sampled on a regular
    grid in map coordinates, as a matrix for a spreadsheet (for a cylinder: its
    unrolled wall only, without the end caps).

How the 3D surface is laid flat (``--projection``):

  * ``plane``: a flat receiver, seen face on. ``v`` follows the global z axis
    projected on the plane (so "up" stays up), unless the plane is horizontal, in
    which case ``u``/``v`` are the global x/y. Coordinates are relative to the
    receiver's centroid.
  * ``cylinder``: a cylindrical receiver (any axis), unrolled. ``u`` is the arc
    length R*theta around the axis, with theta = 0 at the flux-weighted direction
    of the first plotted field (so the hot spot sits in the middle of the map and
    the cut is on the opposite side); ``v`` is the height along the axis from the
    cylinder's centre. The axis and the radius are fitted on the mesh.
  * ``xy``, ``xz``, ``yz``: an orthographic view on two global axes (top view of a
    heliostat field: ``xy``).
  * ``3d``: a 3D view; no grid CSV.
  * ``auto`` (default): ``plane``, else ``cylinder``, else ``3d``.

Usage::

  python -m solsticepy.vtk_convert 90-45-receiver.vtk -o maps --grid 120x60
  solstice-vtk-convert *.vtk --fields Absorbed --with-se

Run with ``--help`` for every option.
"""

from __future__ import division, print_function

import argparse
import csv
import os
import re
import sys
from collections import OrderedDict

import numpy as np

__all__ = ['VTKMesh', 'read_vtk_mesh', 'project', 'grid_sample', 'convert_vtk', 'main']

# Sequential light-to-dark blue ramp used by default for the maps.
SEQUENTIAL_BLUE = ['#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e']
MISSING_COLOR = '#b0b0b0'

PROJECTIONS = ('auto', 'plane', 'cylinder', 'xy', 'xz', 'yz', '3d')


class VTKMesh(object):
	"""Triangle mesh with per-cell data, read from a VTK file.

	Attributes:
	  * points (N x 3 array): vertex coordinates
	  * triangles (M x 3 int array): vertex indices of each triangle
	  * cell_of_triangle (M int array): index of the VTK cell each triangle comes
	    from (polygons with more than 3 vertices are split into triangles)
	  * n_cells (int): number of VTK cells
	  * cell_data (OrderedDict): field name -> (n_cells x n_components) array
	  * title (str): the title line of the file
	"""

	def __init__(self, points, triangles, cell_of_triangle, n_cells, cell_data, title=''):
		self.points = points
		self.triangles = triangles
		self.cell_of_triangle = cell_of_triangle
		self.n_cells = n_cells
		self.cell_data = cell_data
		self.title = title

	def triangle_data(self, name):
		"""Field `name` per triangle (M x n_components)."""
		return self.cell_data[name][self.cell_of_triangle]

	def areas(self):
		p = self.points[self.triangles]
		return 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)

	def normals(self):
		p = self.points[self.triangles]
		n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
		norm = np.linalg.norm(n, axis=1)
		norm[norm == 0] = 1.
		return n / norm[:, None]

	def centroids(self):
		return self.points[self.triangles].mean(axis=1)


class _Tokens(object):
	"""Whitespace-separated tokens of the VTK body, read in order."""

	def __init__(self, text):
		self.tok = text.split()
		self.i = 0

	def more(self):
		return self.i < len(self.tok)

	def next(self):
		if self.i >= len(self.tok):
			raise ValueError('unexpected end of the VTK file')
		t = self.tok[self.i]
		self.i += 1
		return t

	def peek(self):
		return self.tok[self.i] if self.i < len(self.tok) else None

	def numbers(self, n, dtype=float):
		if self.i + n > len(self.tok):
			raise ValueError('unexpected end of the VTK file')
		vals = np.array(self.tok[self.i:self.i + n], dtype=float)
		self.i += n
		return vals.astype(dtype)


_DATA_KEYWORDS = ('SCALARS', 'FIELD', 'NORMALS', 'VECTORS', 'COLOR_SCALARS',
	'TEXTURE_COORDINATES', 'TENSORS', 'CELL_DATA', 'POINT_DATA', 'METADATA')


def _read_attributes(tk, n, data):
	"""Read a CELL_DATA or POINT_DATA section of `n` tuples into `data`."""
	while tk.more():
		kw = tk.peek().upper()
		if kw == 'CELL_DATA' or kw == 'POINT_DATA':
			return
		tk.next()
		if kw == 'SCALARS':
			name = tk.next()
			tk.next()  # data type
			ncomp = 1
			if tk.peek() is not None and re.match(r'^\d+$', tk.peek()):
				ncomp = int(tk.next())
			if tk.peek() is not None and tk.peek().upper() == 'LOOKUP_TABLE':
				tk.next()
				tk.next()
			data[name] = tk.numbers(n * ncomp).reshape(n, ncomp)
		elif kw == 'FIELD':
			tk.next()  # field name
			narrays = int(tk.next())
			for _ in range(narrays):
				name = tk.next()
				ncomp = int(tk.next())
				ntup = int(tk.next())
				tk.next()  # data type
				vals = tk.numbers(ncomp * ntup).reshape(ntup, ncomp)
				if ntup == n:
					data[name] = vals
		elif kw in ('NORMALS', 'VECTORS'):
			name = tk.next()
			tk.next()
			data[name] = tk.numbers(3 * n).reshape(n, 3)
		elif kw == 'COLOR_SCALARS':
			name = tk.next()
			ncomp = int(tk.next())
			data[name] = tk.numbers(ncomp * n).reshape(n, ncomp)
		elif kw == 'TEXTURE_COORDINATES':
			name = tk.next()
			ncomp = int(tk.next())
			tk.next()
			data[name] = tk.numbers(ncomp * n).reshape(n, ncomp)
		elif kw == 'TENSORS':
			name = tk.next()
			tk.next()
			data[name] = tk.numbers(9 * n).reshape(n, 9)
		elif kw == 'LOOKUP_TABLE':
			tk.next()
			size = int(tk.next())
			tk.numbers(4 * size)
		elif kw == 'METADATA':
			# skip the INFORMATION/COMPONENT_NAMES block up to the next keyword
			while tk.more() and tk.peek().upper() not in _DATA_KEYWORDS:
				tk.next()
		else:
			raise ValueError('unsupported VTK keyword %r' % kw)


def read_vtk_mesh(path):
	"""Read an ASCII legacy VTK file holding POLYDATA (or an UNSTRUCTURED_GRID of
	triangles/polygons) with cell data.

	Returns a `VTKMesh`.
	"""
	with open(path, 'r') as f:
		header = f.readline()
		title = f.readline().strip()
		fmt = f.readline().strip().upper()
		body = f.read()
	if not header.lower().startswith('# vtk'):
		raise ValueError('%s: not a legacy VTK file' % path)
	if fmt != 'ASCII':
		raise ValueError('%s: only ASCII VTK files are supported (found %r)' % (path, fmt))

	tk = _Tokens(body)
	points = None
	cells = []
	cell_data = OrderedDict()
	n_cells = None
	dataset = None
	while tk.more():
		kw = tk.next().upper()
		if kw == 'DATASET':
			dataset = tk.next().upper()
			if dataset not in ('POLYDATA', 'UNSTRUCTURED_GRID'):
				raise ValueError('%s: unsupported dataset %s' % (path, dataset))
		elif kw == 'POINTS':
			n = int(tk.next())
			tk.next()
			points = tk.numbers(3 * n).reshape(n, 3)
		elif kw in ('POLYGONS', 'CELLS', 'TRIANGLE_STRIPS'):
			n = int(tk.next())
			size = int(tk.next())
			if tk.peek() is not None and tk.peek().upper() == 'OFFSETS':
				raise ValueError('%s: VTK 5.x OFFSETS/CONNECTIVITY layout is not supported' % path)
			flat = tk.numbers(size, dtype=int)
			j = 0
			for _ in range(n):
				k = flat[j]
				ids = flat[j + 1:j + 1 + k]
				j += 1 + k
				if kw == 'TRIANGLE_STRIPS':
					# a strip is one cell made of several triangles
					cells.append(('strip', ids))
				else:
					cells.append(('poly', ids))
		elif kw == 'CELL_TYPES':
			n = int(tk.next())
			tk.numbers(n, dtype=int)
		elif kw in ('VERTICES', 'LINES'):
			n = int(tk.next())
			size = int(tk.next())
			tk.numbers(size, dtype=int)
			raise ValueError('%s: VERTICES/LINES cells are not supported (ray-path files cannot be mapped)' % path)
		elif kw == 'CELL_DATA':
			n_cells = int(tk.next())
			_read_attributes(tk, n_cells, cell_data)
		elif kw == 'POINT_DATA':
			n = int(tk.next())
			_read_attributes(tk, n, OrderedDict())  # point data are not used
		elif kw == 'FIELD':
			# dataset-level field data: skip
			tk.next()
			narrays = int(tk.next())
			for _ in range(narrays):
				tk.next()
				ncomp = int(tk.next())
				ntup = int(tk.next())
				tk.next()
				tk.numbers(ncomp * ntup)
		else:
			raise ValueError('%s: unsupported VTK keyword %r' % (path, kw))

	if points is None or not cells:
		raise ValueError('%s: no polygon mesh found' % path)
	if n_cells is None:
		n_cells = len(cells)
	if n_cells != len(cells):
		raise ValueError('%s: %d cells but CELL_DATA has %d values' % (path, len(cells), n_cells))

	tris = []
	owner = []
	for ic, (kind, ids) in enumerate(cells):
		if len(ids) < 3:
			continue
		if kind == 'strip':
			for t in range(len(ids) - 2):
				a, b, c = ids[t], ids[t + 1], ids[t + 2]
				tris.append((a, b, c) if t % 2 == 0 else (b, a, c))
				owner.append(ic)
		else:
			for t in range(1, len(ids) - 1):
				tris.append((ids[0], ids[t], ids[t + 1]))
				owner.append(ic)
	return VTKMesh(points, np.array(tris, dtype=int), np.array(owner, dtype=int), n_cells, cell_data, title)


def _columns(name, values):
	"""Column names and data columns of a field."""
	ncomp = values.shape[1]
	if ncomp == 1:
		return [name], [values[:, 0]]
	if ncomp == 2:
		return [name, name + '_SE'], [values[:, 0], values[:, 1]]
	if ncomp == 3:
		return [name + '_x', name + '_y', name + '_z'], [values[:, i] for i in range(3)]
	return ['%s_%d' % (name, i) for i in range(ncomp)], [values[:, i] for i in range(ncomp)]


def field_values(mesh, name, se=False):
	"""Per-triangle scalar values of field `name` (estimate, or its standard error
	with se=True). Missing values (-1 in the ``*_map`` fields of solpp's
	receivers.vtk) are NaN."""
	v = mesh.triangle_data(name)
	col = 1 if (se and v.shape[1] >= 2) else 0
	out = v[:, col].astype(float)
	if name.endswith('_map'):
		out[v[:, 0] == -1] = np.nan
	return out


def _unit(v):
	return v / np.linalg.norm(v)


def _plane_basis(normal):
	"""Map axes (u, v) of a plane: v is the global z projected on the plane,
	or the plane is horizontal and (u, v) = (x, y)."""
	z = np.array([0., 0., 1.])
	vz = z - np.dot(z, normal) * normal
	if np.linalg.norm(vz) < 1e-6:
		u = np.array([1., 0., 0.])
		u = _unit(u - np.dot(u, normal) * normal)
		v = np.cross(normal, u)
		if np.dot(v, np.array([0., 1., 0.])) < 0:
			u, v = -u, -v
		return u, v
	v = _unit(vz)
	u = np.cross(v, normal)
	return u, v


def _cylinder_parts(n, axis, tol):
	"""Masks of the wall (normal perpendicular to the axis) and cap (normal
	along the axis) triangles."""
	c = np.abs(np.dot(n, axis))
	return c < tol, c > np.sqrt(1. - tol * tol)


def detect_shape(mesh, tol_deg=1.0):
	"""Return ('plane', normal), ('cylinder', axis) or ('other', None).

	A cylinder may have flat end caps (Solstice closes its cylinders with two
	discs)."""
	n = mesh.normals()
	a = mesh.areas()
	keep = a > 0
	n, a = n[keep], a[keep]
	if len(n) == 0:
		return 'other', None
	tol = np.sin(np.radians(tol_deg))
	_, s, vt = np.linalg.svd(n * np.sqrt(a / a.sum())[:, None], full_matrices=False)
	# a plane: every normal is parallel to the main direction (either orientation)
	if np.all(np.linalg.norm(np.cross(n, vt[0]), axis=1) < tol):
		return 'plane', vt[0]
	# a cylinder: the wall normals are perpendicular to the axis and point in
	# several directions around it; the other normals (caps) are along the axis
	pts = mesh.points[mesh.triangles][keep]
	best = None
	for axis in vt:
		wall, cap = _cylinder_parts(n, axis, tol)
		if not np.all(wall | cap) or a[wall].sum() < 0.5 * a.sum():
			continue
		nw = n[wall]
		if np.max(np.linalg.norm(np.cross(nw, nw[0]), axis=1)) < np.sin(np.radians(10.)):
			continue
		# the wall vertices must lie on one cylinder, the caps at its two ends
		pw = pts[wall].reshape(-1, 3)
		centre, r, height = _fit_cylinder(pw, axis)
		d = pw - centre
		dist = np.linalg.norm(d - np.outer(np.dot(d, axis), axis), axis=1)
		if r <= 0 or np.max(np.abs(dist - r)) > 0.01 * r:
			continue
		if cap.any():
			hc = np.abs(np.dot(pts[cap].reshape(-1, 3) - centre, axis))
			dc = pts[cap].reshape(-1, 3) - centre
			rc = np.linalg.norm(dc - np.outer(np.dot(dc, axis), axis), axis=1)
			if np.max(np.abs(hc - 0.5 * height)) > 0.01 * max(height, r) or np.max(rc) > 1.01 * r:
				continue
		if best is None or a[wall].sum() > best[0]:
			best = (a[wall].sum(), axis)
	if best is not None:
		return 'cylinder', best[1]
	return 'other', None


def _fit_cylinder(points, axis):
	"""Centre (on the axis, mid-height) and radius of a cylinder of known axis,
	fitted on the points of its wall."""
	axis = _unit(axis)
	e1 = np.cross(axis, [1., 0., 0.])
	if np.linalg.norm(e1) < 0.1:
		e1 = np.cross(axis, [0., 1., 0.])
	e1 = _unit(e1)
	e2 = np.cross(axis, e1)
	x = np.dot(points, e1)
	y = np.dot(points, e2)
	# algebraic circle fit: x^2 + y^2 = 2 a x + 2 b y + c
	A = np.column_stack([2 * x, 2 * y, np.ones_like(x)])
	sol = np.linalg.lstsq(A, x * x + y * y, rcond=None)[0]
	a, b, c = sol
	r = np.sqrt(c + a * a + b * b)
	h = np.dot(points, axis)
	centre = a * e1 + b * e2 + 0.5 * (h.min() + h.max()) * axis
	return centre, r, h.max() - h.min()


class Projection(object):
	"""2D (or 3D) coordinates of the mesh for maps and grids.

	Attributes:
	  * kind: 'plane', 'cylinder', 'xy', 'xz', 'yz' or '3d'
	  * tri_uv (M x 3 x 2 array): 2D coordinates of each triangle's vertices
	    (None for '3d'); the triangles cut by the seam of an unrolled cylinder are
	    moved to one side
	  * cell_uv (M x 2 array): 2D coordinates of each triangle's centroid
	  * part (M int array or None): for a cylinder, 0 for the wall, +1 for the
	    cap at the top end of the axis, -1 for the cap at the bottom end
	  * labels: axis labels
	  * info: text describing the projection
	"""

	def __init__(self, kind, tri_uv, labels, info, part=None):
		self.kind = kind
		self.tri_uv = tri_uv
		self.cell_uv = None if tri_uv is None else tri_uv.mean(axis=1)
		self.part = part
		self.labels = labels
		self.info = info


def project(mesh, kind='auto', weights=None):
	"""Lay the mesh flat. `weights` (per triangle) sets the centre of an unrolled
	cylinder (the flux-weighted direction); see the module documentation."""
	if kind not in PROJECTIONS:
		raise ValueError('unknown projection %r' % kind)
	pts = mesh.points[mesh.triangles]  # M x 3 x 3
	if kind in ('auto', 'plane', 'cylinder'):
		shape, vec = detect_shape(mesh)
		if kind == 'auto':
			kind = shape if shape != 'other' else '3d'
		elif kind != shape:
			raise ValueError('the mesh is not a %s (detected: %s); try --projection auto, xy, xz, yz or 3d' % (kind, shape))

	if kind == 'plane':
		normal = vec
		u, v = _plane_basis(normal)
		a = mesh.areas()
		c = (mesh.centroids() * a[:, None]).sum(axis=0) / a.sum()
		d = pts - c
		uv = np.stack([np.dot(d, u), np.dot(d, v)], axis=-1)
		info = 'plane, normal (%.3f, %.3f, %.3f), centre (%.3f, %.3f, %.3f)' % (tuple(normal) + tuple(c))
		return Projection('plane', uv, ('u [m]', 'v [m]'), info)

	if kind == 'cylinder':
		axis = _unit(vec)
		# orient the axis along its main global component (+z for a vertical
		# receiver), so that "up" stays up on the map
		if axis[np.argmax(np.abs(axis))] < 0:
			axis = -axis
		wall, cap = _cylinder_parts(mesh.normals(), axis, np.sin(np.radians(1.)))
		wall = wall | ~cap  # degenerate triangles go with the wall
		centre, r, height = _fit_cylinder(pts[wall].reshape(-1, 3), axis)
		e1 = np.cross(axis, [1., 0., 0.]) if abs(axis[0]) < 0.9 else np.cross(axis, [0., 1., 0.])
		e1 = _unit(e1)
		cen = mesh.centroids() - centre
		radial = cen - np.dot(cen, axis)[:, None] * axis
		if weights is not None:
			w = np.nan_to_num(np.asarray(weights, dtype=float)) * mesh.areas()
			w[(w < 0) | ~wall] = 0
			if w.sum() > 0:
				d = (radial * w[:, None]).sum(axis=0)
				if np.linalg.norm(d) > 1e-9 * w.sum():
					e1 = _unit(d)
		e2 = np.cross(axis, e1)
		# put the seam (theta = +-pi) on the wall vertex closest to it, so that the
		# map has straight ends when the mesh has generator lines
		wv = pts[wall].reshape(-1, 3) - centre
		phi = np.arctan2(np.dot(wv, e2), np.dot(wv, e1))
		k = np.argmin(np.pi - np.abs(phi))
		delta = phi[k] - np.pi if phi[k] > 0 else phi[k] + np.pi
		e1, e2 = np.cos(delta) * e1 + np.sin(delta) * e2, -np.sin(delta) * e1 + np.cos(delta) * e2
		d = pts - centre
		x1 = np.dot(d, e1)
		x2 = np.dot(d, e2)
		h = np.dot(d, axis)
		theta = np.arctan2(x2, x1)
		# triangles across the seam (theta = +-pi): move their negative vertices by 2 pi
		span = theta.max(axis=1) - theta.min(axis=1)
		cut = span > np.pi
		theta[cut] = np.where(theta[cut] < 0, theta[cut] + 2 * np.pi, theta[cut])
		# keep the cut triangles on the side where their centroid was
		tc = np.arctan2(np.dot(cen, e2), np.dot(cen, e1))
		back = cut & (tc < 0)
		theta[back] -= 2 * np.pi
		u = r * theta
		v = h.copy()
		# caps: discs seen along the axis, attached above and below the wall at
		# theta = 0 like the net of a box (the rim point at theta = 0 touches the wall)
		part = np.zeros(len(pts), dtype=int)
		gap = 0.05 * max(height, 2 * r)
		hc = h[cap].mean(axis=1) if cap.any() else np.array([])
		top = np.zeros(len(pts), dtype=bool)
		bottom = np.zeros(len(pts), dtype=bool)
		top[cap] = hc >= 0
		bottom[cap] = hc < 0
		u[cap] = x2[cap]
		v[top] = 0.5 * height + gap + r - x1[top]
		v[bottom] = -(0.5 * height + gap + r) + x1[bottom]
		part[top] = 1
		part[bottom] = -1
		uv = np.stack([u, v], axis=-1)
		info = ('cylinder, axis (%.3f, %.3f, %.3f), centre (%.3f, %.3f, %.3f), radius %.4f m, height %.4f m, '
			'theta = 0 towards (%.3f, %.3f, %.3f)') % (tuple(axis) + tuple(centre) + (r, height) + tuple(e1))
		if cap.any():
			info += ', end caps drawn above/below the wall'
		return Projection('cylinder', uv, ('arc length R*theta [m]', 'height along axis [m]'), info, part)

	if kind in ('xy', 'xz', 'yz'):
		i, j = ['xyz'.index(ch) for ch in kind]
		uv = pts[:, :, [i, j]]
		return Projection(kind, uv, ('%s [m]' % kind[0], '%s [m]' % kind[1]), 'orthographic %s view' % kind)

	return Projection('3d', None, ('x [m]', 'y [m]', 'z [m]'), '3D view')


def grid_sample(tri_uv, values, nu, nv):
	"""Sample per-triangle values on a regular nu x nv grid covering the map.

	Each grid point takes the value of the triangle containing it (no smoothing,
	so each Monte-Carlo cell estimate is kept as is); points outside the mesh are
	NaN. Returns (u_centres, v_centres, grid[nv, nu])."""
	umin, vmin = tri_uv.reshape(-1, 2).min(axis=0)
	umax, vmax = tri_uv.reshape(-1, 2).max(axis=0)
	du = (umax - umin) / nu
	dv = (vmax - vmin) / nv
	uc = umin + du * (np.arange(nu) + 0.5)
	vc = vmin + dv * (np.arange(nv) + 0.5)
	grid = np.full((nv, nu), np.nan)
	eps = 1e-9
	for t in range(len(tri_uv)):
		p = tri_uv[t]
		lo = p.min(axis=0)
		hi = p.max(axis=0)
		i0 = max(int(np.ceil((lo[0] - umin) / du - 0.5)), 0)
		i1 = min(int(np.floor((hi[0] - umin) / du - 0.5)), nu - 1)
		j0 = max(int(np.ceil((lo[1] - vmin) / dv - 0.5)), 0)
		j1 = min(int(np.floor((hi[1] - vmin) / dv - 0.5)), nv - 1)
		if i1 < i0 or j1 < j0:
			continue
		U, V = np.meshgrid(uc[i0:i1 + 1], vc[j0:j1 + 1])
		(x0, y0), (x1, y1), (x2, y2) = p
		det = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
		if abs(det) < 1e-300:
			continue
		l0 = ((y1 - y2) * (U - x2) + (x2 - x1) * (V - y2)) / det
		l1 = ((y2 - y0) * (U - x2) + (x0 - x2) * (V - y2)) / det
		l2 = 1 - l0 - l1
		inside = (l0 >= -eps) & (l1 >= -eps) & (l2 >= -eps)
		sub = grid[j0:j1 + 1, i0:i1 + 1]
		sub[inside] = values[t]
	return uc, vc, grid


def _safe(name):
	return re.sub(r'[^A-Za-z0-9_.+-]+', '_', name)


def _make_cmap(name):
	from matplotlib import colors
	import matplotlib
	if name in (None, 'default'):
		cmap = colors.LinearSegmentedColormap.from_list('solstice_blue', SEQUENTIAL_BLUE)
	else:
		try:
			cmap = matplotlib.colormaps[name].copy()
		except AttributeError:  # matplotlib < 3.5
			from matplotlib import cm
			cmap = cm.get_cmap(name)
	cmap.set_bad(MISSING_COLOR)
	return cmap


def plot_map(path, mesh, proj, values, title, cbar_label, cmap=None, vmin=None, vmax=None, dpi=150, view=None):
	"""Write a PNG map of per-triangle `values`."""
	from matplotlib.figure import Figure
	from matplotlib.backends.backend_agg import FigureCanvasAgg
	from matplotlib import colors

	cm = _make_cmap(cmap)
	finite = values[np.isfinite(values)]
	lo = vmin if vmin is not None else (finite.min() if finite.size else 0.)
	hi = vmax if vmax is not None else (finite.max() if finite.size else 1.)
	if hi <= lo:
		hi = lo + 1.
	norm = colors.Normalize(vmin=lo, vmax=hi)

	if proj.kind == '3d':
		from mpl_toolkits.mplot3d.art3d import Poly3DCollection
		fig = Figure(figsize=(8, 6.5))
		FigureCanvasAgg(fig)
		ax = fig.add_subplot(111, projection='3d')
		pts = mesh.points[mesh.triangles]
		fc = cm(norm(np.ma.masked_invalid(values)))
		coll = Poly3DCollection(pts, facecolors=fc, edgecolors=fc, linewidths=0.1)
		ax.add_collection3d(coll)
		if view is not None:
			ax.view_init(elev=view[0], azim=view[1])
		lo3 = mesh.points.min(axis=0)
		hi3 = mesh.points.max(axis=0)
		mid = 0.5 * (lo3 + hi3)
		half = 0.5 * (hi3 - lo3).max()
		ax.set_xlim(mid[0] - half, mid[0] + half)
		ax.set_ylim(mid[1] - half, mid[1] + half)
		ax.set_zlim(mid[2] - half, mid[2] + half)
		ax.set_xlabel(proj.labels[0])
		ax.set_ylabel(proj.labels[1])
		ax.set_zlabel(proj.labels[2])
		from matplotlib.cm import ScalarMappable
		sm = ScalarMappable(norm=norm, cmap=cm)
		sm.set_array([])
		fig.colorbar(sm, ax=ax, shrink=0.7, pad=0.12, label=cbar_label)
	else:
		from matplotlib.collections import PolyCollection
		uv = proj.tri_uv
		span = uv.reshape(-1, 2).max(axis=0) - uv.reshape(-1, 2).min(axis=0)
		aspect = span[1] / span[0] if span[0] > 0 else 1.
		w = 8.
		h = min(max(w * aspect, 2.5), 10.) + 1.2
		fig = Figure(figsize=(w + 1.5, h))
		FigureCanvasAgg(fig)
		ax = fig.add_subplot(111)
		coll = PolyCollection(uv, array=np.ma.masked_invalid(values), cmap=cm, norm=norm,
			edgecolors='face', linewidths=0.2)
		ax.add_collection(coll)
		ax.autoscale_view()
		ax.set_aspect('equal')
		ax.set_xlabel(proj.labels[0])
		ax.set_ylabel(proj.labels[1])
		for s in ('top', 'right'):
			ax.spines[s].set_visible(False)
		fig.colorbar(coll, ax=ax, label=cbar_label, fraction=0.046, pad=0.04)
	ax.set_title(title, fontsize=11)
	fig.savefig(path, dpi=dpi, bbox_inches='tight')


def _is_flux(name):
	return 'flux' in name.lower() or name.endswith('_map')


def _is_flux_density(name):
	"""Per-triangle flux density maps (solmaps "*_faces_*_flux", solpp "*_map")."""
	return ('_faces_' in name and name.lower().endswith('flux')) or name.endswith('_map')


def _select_fields(mesh, patterns):
	"""Fields to plot: those matching one of `patterns` (exact name or
	case-insensitive substring), else every field that is not all zero/missing."""
	names = list(mesh.cell_data.keys())
	if patterns:
		out = []
		for p in patterns:
			hits = [n for n in names if n == p] or [n for n in names if p.lower() in n.lower()]
			if not hits:
				raise ValueError('no field matches %r; fields: %s' % (p, ', '.join(names)))
			out.extend(h for h in hits if h not in out)
		return out
	out = []
	for n in names:
		if mesh.cell_data[n].shape[1] > 2:
			continue  # normals, vectors
		v = field_values(mesh, n)
		if np.any(np.isfinite(v) & (v != 0)):
			out.append(n)
	return out


def convert_vtk(vtkfile, outdir=None, fields=None, projection='auto', grid=None, with_se=False,
		cmap=None, vmin=None, vmax=None, dpi=150, png=True, view=None, verbose=True):
	"""Convert one VTK file. Returns the list of files written.

	Arguments: see the command line options (``--help``); `grid` is a (nu, nv)
	tuple or None."""
	mesh = read_vtk_mesh(vtkfile)
	base = os.path.splitext(os.path.basename(vtkfile))[0]
	outdir = outdir or os.path.dirname(os.path.abspath(vtkfile))
	if not os.path.isdir(outdir):
		os.makedirs(outdir)
	written = []

	plot_fields = _select_fields(mesh, fields)
	weights = field_values(mesh, plot_fields[0]) if plot_fields else None
	proj = project(mesh, projection, weights=weights)
	if verbose:
		print('%s: %d triangles, %d fields; %s' % (vtkfile, len(mesh.triangles), len(mesh.cell_data), proj.info))

	area = mesh.areas()
	cen = mesh.centroids()
	nrm = mesh.normals()

	# per-cell table
	header = ['triangle', 'vtk_cell', 'x', 'y', 'z', 'area', 'nx', 'ny', 'nz']
	cols = [np.arange(len(area)), mesh.cell_of_triangle, cen[:, 0], cen[:, 1], cen[:, 2], area,
		nrm[:, 0], nrm[:, 1], nrm[:, 2]]
	if proj.cell_uv is not None:
		header += ['u', 'v']
		cols += [proj.cell_uv[:, 0], proj.cell_uv[:, 1]]
	if proj.part is not None:
		header += ['part']
		cols += [proj.part]
	for name, values in mesh.cell_data.items():
		h, c = _columns(name, values[mesh.cell_of_triangle])
		header += h
		cols += c
	fn = os.path.join(outdir, base + '_cells.csv')
	with open(fn, 'w') as f:
		f.write('# source: %s; projection: %s\n' % (os.path.basename(vtkfile), proj.info))
		f.write(','.join(header) + '\n')
		np.savetxt(f, np.column_stack(cols), delimiter=',', fmt='%.10g')
	written.append(fn)

	# summary
	fn = os.path.join(outdir, base + '_summary.csv')
	with open(fn, 'w') as f:
		wr = csv.writer(f, lineterminator='\n')
		wr.writerow(['field', 'min', 'max', 'area_weighted_mean', 'integral_value_x_area', 'area_with_data'])
		for name, values in mesh.cell_data.items():
			if values.shape[1] > 2:
				continue
			v = field_values(mesh, name)
			ok = np.isfinite(v)
			if not ok.any():
				wr.writerow([name, '', '', '', '', 0])
				continue
			integral = (v[ok] * area[ok]).sum()
			wr.writerow([name, '%.10g' % v[ok].min(), '%.10g' % v[ok].max(),
				'%.10g' % (integral / area[ok].sum()), '%.10g' % integral, '%.10g' % area[ok].sum()])
			if verbose and _is_flux_density(name):
				print('  %-32s max %12.6g   integral %12.6g' % (name, v[ok].max(), integral))
	written.append(fn)

	if grid and proj.tri_uv is None and verbose:
		print('  no grid for a 3D view (choose --projection plane, cylinder, xy, xz or yz)')
	for name in plot_fields:
		variants = [(False, name)]
		if with_se and mesh.cell_data[name].shape[1] >= 2:
			variants.append((True, name + '_SE'))
		for se, label in variants:
			v = field_values(mesh, name, se=se)
			if png:
				fn = os.path.join(outdir, '%s_%s.png' % (base, _safe(label)))
				unit = ' [W/m2]' if _is_flux_density(name) else (' [W]' if _is_flux(name) else '')
				title = '%s - %s' % (base, label)
				plot_map(fn, mesh, proj, v, title, label + unit, cmap=cmap,
					vmin=None if se else vmin, vmax=None if se else vmax, dpi=dpi, view=view)
				written.append(fn)
			if grid and proj.tri_uv is not None:
				sel = np.ones(len(v), dtype=bool) if proj.part is None else (proj.part == 0)
				uc, vc, g = grid_sample(proj.tri_uv[sel], v[sel], grid[0], grid[1])
				fn = os.path.join(outdir, '%s_%s_grid.csv' % (base, _safe(label)))
				with open(fn, 'w') as f:
					f.write('# %s on a %dx%d grid; first row: u of the columns, first column: v of the rows; '
						'NaN outside the mesh; %s\n' % (label, grid[0], grid[1], proj.info))
					f.write('v\\u,' + ','.join('%.6g' % x for x in uc) + '\n')
					# top row = highest v, as on the PNG
					for j in range(len(vc) - 1, -1, -1):
						f.write('%.6g,' % vc[j] + ','.join('%.8g' % x for x in g[j]) + '\n')
				written.append(fn)
	if verbose:
		for fn in written:
			print('  wrote %s' % fn)
	return written


def _parse_grid(s):
	m = re.match(r'^\s*(\d+)\s*[xX*,]\s*(\d+)\s*$', s)
	if not m:
		raise argparse.ArgumentTypeError('expected NUxNV, e.g. 120x60')
	return int(m.group(1)), int(m.group(2))


def main(argv=None):
	ap = argparse.ArgumentParser(
		description='Convert Solstice VTK files (solmaps receiver maps, solpp receivers.vtk/primaries.vtk) '
			'to CSV tables and PNG maps, without ParaView.')
	ap.add_argument('vtk', nargs='+', help='VTK file(s)')
	ap.add_argument('-o', '--outdir', help='output folder (default: next to each VTK file)')
	ap.add_argument('-f', '--fields', nargs='+', metavar='FIELD',
		help='fields to plot: exact names or case-insensitive parts of names '
			'(default: every field that is not all zero)')
	ap.add_argument('-p', '--projection', choices=PROJECTIONS, default='auto',
		help='how to lay the surface flat (default: auto)')
	ap.add_argument('-g', '--grid', type=_parse_grid, metavar='NUxNV',
		help='also write each plotted field sampled on a regular NUxNV grid (CSV matrix)')
	ap.add_argument('--with-se', action='store_true', help='also map the Monte-Carlo standard error of each field')
	ap.add_argument('--no-png', action='store_true', help='write the CSV files only')
	ap.add_argument('--cmap', default='default',
		help='matplotlib colormap (default: a light-to-dark blue ramp)')
	ap.add_argument('--vmin', type=float, help='lower end of the colour scale')
	ap.add_argument('--vmax', type=float, help='upper end of the colour scale (same scale for several maps)')
	ap.add_argument('--view', type=float, nargs=2, metavar=('ELEV', 'AZIM'),
		help='camera of the 3D view, in degrees (e.g. --view -30 60 to look from below)')
	ap.add_argument('--dpi', type=int, default=150, help='PNG resolution (default: 150)')
	ap.add_argument('-q', '--quiet', action='store_true')
	args = ap.parse_args(argv)

	status = 0
	for fn in args.vtk:
		try:
			convert_vtk(fn, outdir=args.outdir, fields=args.fields, projection=args.projection, grid=args.grid,
				with_se=args.with_se, cmap=args.cmap, vmin=args.vmin, vmax=args.vmax, dpi=args.dpi,
				png=not args.no_png, view=args.view, verbose=not args.quiet)
		except (ValueError, IOError) as e:
			sys.stderr.write('error: %s\n' % e)
			status = 1
	return status


if __name__ == '__main__':
	sys.exit(main())
