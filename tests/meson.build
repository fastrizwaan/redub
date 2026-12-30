# SPDX-License-Identifier: GPL-3.0-or-later
test('unit', python,
  args: ['-m', 'unittest', 'discover', '-s', meson.current_source_dir()],
  env: {'PYTHONPATH': meson.project_source_root() / 'src'},
)
