# SPDX-License-Identifier: GPL-3.0-or-later
project('redub',
  version: '0.2.0',
  license: 'GPL-3.0-or-later',
  meson_version: '>= 1.1.0',
)

app_id = 'io.github.fastrizwaan.Redub'
python = import('python').find_installation('python3')
prefix = get_option('prefix')
pkgdatadir = prefix / get_option('datadir') / meson.project_name()

subdir('data')
subdir('src')
subdir('tests')

import('gnome').post_install(
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
