# SPDX-License-Identifier: GPL-3.0-or-later
install_data(app_id + '.desktop', install_dir: get_option('datadir') / 'applications')
install_data(app_id + '.metainfo.xml', install_dir: get_option('datadir') / 'metainfo')
install_subdir('icons', install_dir: get_option('datadir'))

desktop_file_validate = find_program('desktop-file-validate', required: false)
if desktop_file_validate.found()
  test('desktop file', desktop_file_validate, args: files(app_id + '.desktop'))
endif
appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
  # Drop the override once the project has a homepage.
  test('metainfo', appstreamcli,
    args: ['validate', '--no-net', '--explain', '--override=url-homepage-missing=info', files(app_id + '.metainfo.xml')])
endif
