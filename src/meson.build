# SPDX-License-Identifier: GPL-3.0-or-later
install_subdir('redub',
  install_dir: pkgdatadir,
  exclude_directories: ['__pycache__', 'engine/__pycache__', 'ui/__pycache__'],
)

configure_file(
  input: 'redub.in',
  output: 'redub',
  configuration: {'PYTHON': python.full_path(), 'pkgdatadir': pkgdatadir},
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)
