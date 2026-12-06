"""Explicit bounded offline executable smoke; synthetic output, no network."""
import json
import os
from pathlib import Path
import sys
from threading import Timer

SMOKE_TIMEOUT = 60


def _write_report(root, result):
    with (root / 'smoke-result.json').open('x', encoding='utf-8') as target:
        json.dump(result, target, sort_keys=True)


def _timeout(root, result):
    try:
        _write_report(root, dict(result, status='failed', error_type='TimeoutError'))
    finally:
        # Only the isolated Offline smoke process is interrupted.
        os._exit(124)


def main(args, gui_module):
    if len(args) != 1:
        if sys.stderr is not None:
            print('Provide one new absolute directory for the Offline smoke report.', file=sys.stderr)
        return 2
    try:
        return run(args[0], gui_module)
    except (OSError, ValueError):
        if sys.stderr is not None:
            print('Could not create or write the Offline smoke report directory.', file=sys.stderr)
        return 2
    except Exception as error:
        if sys.stderr is not None:
            print(f'Offline smoke setup failed ({type(error).__name__}).', file=sys.stderr)
        return 1


def _check_frozen_auth(root, synthetic, gmail, drive, gui_module, result):
    from types import SimpleNamespace
    from unittest.mock import patch
    from googleapiclient import discovery
    from legacyOAuth import oauth_paths, save_token

    extract = Path(sys._MEIPASS)
    if gui_module is not None:
        assert gui_module.resource_path('logo.png').is_relative_to(extract)
    oauth_root = synthetic / 'GDGoC-BME' / 'CertificateGenerator' / 'GoogleOAuth'
    config = oauth_root / 'config' / 'client_secret.json'
    sources = {}
    with patch.object(drive.InstalledAppFlow, 'from_client_secrets_file',
                      side_effect=AssertionError('OAuth is forbidden in smoke')):
        for authenticate, expected in ((gmail.get_gmail_service, gmail.GmailAuthError),
                                       (drive.Authenticate, drive.DriveAuthError)):
            try:
                authenticate()
            except expected as error:
                assert str(config) in str(error)
            else:
                raise AssertionError('Accepted missing frozen OAuth configuration')
        result['frozen_oauth_missing_config'] = True
        config.parent.mkdir(parents=True)
        config.write_text('{}', encoding='utf-8')
        for channel in ('gmail', 'drive'):
            client, token = oauth_paths(channel, extract / 'client_secret.json', extract / 'token.json')
            assert client == config and token.parent == oauth_root / 'tokens'
            assert not token.is_relative_to(extract)
            save_token(token, '{"synthetic":true}')
            sources[channel] = (client, token)
        assert sources['gmail'][1] != sources['drive'][1]
        with patch.object(sys, '_MEIPASS', str(root / 'other-extraction')):
            for channel, paths in sources.items():
                assert oauth_paths(channel, extract, extract) == paths
            credentials = SimpleNamespace(valid=True, expired=False)
            with patch.object(drive.Credentials, 'from_authorized_user_file', return_value=credentials) as load:
                with patch.object(discovery, 'build', return_value='mock Gmail'):
                    assert gmail.get_gmail_service() == 'mock Gmail'
                with patch.object(drive, 'build', return_value='mock Drive'):
                    assert drive.Authenticate() == 'mock Drive'
            assert [call.args for call in load.call_args_list] == [
                (str(sources['gmail'][1]), gmail.GMAIL_SCOPES),
                (str(sources['drive'][1]), drive.SCOPES),
            ]
    result['frozen_oauth_persistent_paths'] = True


def _exercise_widgets(gui, directory, result):
    """Use the production Tk callbacks with a synthetic file picker and viewer."""
    import _tkinter
    from base64 import urlsafe_b64decode
    from email import policy
    from email.parser import BytesParser
    import shutil
    import tempfile
    import time
    import tkinter as tk
    import certificateDistribution as gmail

    def descendants(parent):
        for child in parent.winfo_children():
            yield child
            yield from descendants(child)

    def button(parent, label):
        return next(widget for widget in descendants(parent)
                    if widget.winfo_class() in ('Button', 'TButton')
                    and widget.cget('text') == label and widget.winfo_viewable())

    def has_logo(parent):
        return any(widget.winfo_class() in ('Label', 'TLabel') and widget.cget('image')
                   for widget in descendants(parent) if widget.winfo_viewable())

    def wait_for_mapping(widget):
        # Windows can map the top-level before its canvas children become viewable.
        until = time.monotonic() + 3
        while not has_logo(widget) and time.monotonic() < until:
            if not widget.tk.dooneevent(_tkinter.DONT_WAIT):
                time.sleep(.01)
        assert has_logo(widget), 'The window logo did not become viewable'

    messages = []
    previews = []
    errors = []
    exports = directory / 'batch'
    exports.mkdir()
    csv = directory / 'attendees.csv'
    csv.write_text('First Name,Last Name,Checkin Date (UTC)\nSmoke,Participant,2026-11-28\n',
                   encoding='utf-8')
    destination = directory
    native_tk = tk.Tk
    sent = []
    gmail_folder = directory / 'output' / 'SYNTHETIC - Gmail Acceptance Test - 2026-12-06'

    class FakeGmail:
        def users(self):return self
        def messages(self):return self
        def getProfile(self, **kwargs):
            from types import SimpleNamespace
            return SimpleNamespace(execute=lambda:{'emailAddress':'sender@example.test'})
        def send(self, *, userId, body):
            from types import SimpleNamespace
            assert userId == 'me'
            sent.append(BytesParser(policy=policy.default).parsebytes(urlsafe_b64decode(body['raw'])))
            return SimpleNamespace(execute=lambda:{'id':'synthetic-offline-message'})

    def drive(root):
        nonlocal destination
        root.update_idletasks()
        chooser = next(widget for widget in root.winfo_children() if isinstance(widget, tk.Toplevel))
        assert root.state() == 'withdrawn' and chooser.state() == 'normal'
        wait_for_mapping(chooser)
        result['chooser_started'] = True
        if result['frozen']:
            button(chooser, 'Open official mode').invoke()
            assert chooser.state() == 'normal' and root.state() == 'withdrawn'
            assert messages.pop() == 'Official mode unavailable in packaged build'
            assert 'officialUI' not in sys.modules
            result['official_gui_blocked'] = True

        button(chooser, 'Open offline mode').invoke()
        root.update_idletasks()
        assert root.state() == 'normal' and chooser.state() == 'withdrawn'
        wait_for_mapping(root)
        result['offline_opened'] = True
        if result['frozen']:
            button(root, 'Official mode').invoke()
            assert root.state() == 'normal' and chooser.state() == 'withdrawn'
            assert messages.pop() == 'Official mode unavailable in packaged build'
            assert 'officialUI' not in sys.modules
            result['offline_official_shortcut_blocked'] = True

        entries = {int(widget.grid_info()['row']): widget for widget in descendants(root)
                   if widget.winfo_class() == 'Entry' and widget.winfo_viewable()}
        for row, value in ((3, 'SYNTHETIC - Gmail Acceptance Test'), (4, '06/12/2026'), (5, 'Synthetic Gmail Test')):
            entries[row].insert(0, value)
        output = next(widget for widget in descendants(root)
                      if widget.winfo_class() == 'TCombobox' and 'Both' in widget.cget('values'))
        output.set('Both')
        button(root, 'Preview Single Certificate').invoke()
        assert len(previews) == 1 and previews[0].is_file() and previews[0].is_relative_to(directory)
        assert previews[0].suffix.lower() == '.jpg'
        result['preview_generated'] = True
        gmail_folder.mkdir(parents=True)
        destination = gmail_folder
        output.set('PDF')
        button(root, 'Generate Single Certificate').invoke()
        pdf = gmail_folder / 'Synthetic Gmail Test.pdf'
        assert list(gmail_folder.glob('*.pdf')) == [pdf] and not list(gmail_folder.glob('*.jpg'))
        shutil.copyfile(pdf, directory / pdf.name)
        result['offline_single_generated'] = True
        destination = exports
        output.set('Both')
        button(root, 'Select CSV File').invoke()
        button(root, 'Generate Certificates').invoke()
        assert len(list(exports.glob('*.jpg'))) == len(list(exports.glob('*.pdf'))) == 1
        jpg, = exports.glob('*.jpg')
        shutil.copyfile(jpg, directory / jpg.name)
        assert not messages, 'Unexpected Offline dialog'
        result['offline_batch_generated'] = True

        result['stage'] = 'oauth_only_gmail_ui'
        csv.write_text('First Name,Last Name,Email,Checkin Date (UTC)\n'
                       'Synthetic,Gmail Test,synthetic@example.test,2026-12-06\n', encoding='utf-8')
        button(root, 'Select CSV File').invoke()
        button(root, 'Preview Email Distribution').invoke()
        assert not messages, messages
        result['stage'] = 'oauth_only_gmail_compose'
        template = next(widget for widget in root.winfo_children()
                        if isinstance(widget, tk.Toplevel) and widget.title() == 'Email Template')
        template.update_idletasks()
        send_button = next(widget for widget in descendants(template)
                           if widget.winfo_class() == 'Button' and widget.cget('text') == 'Send Matched Emails')
        result['stage'] = 'oauth_only_gmail_send'
        send_button.invoke()
        assert not messages, messages
        assert len(sent) == 1 and sent[0]['To'] == 'synthetic@example.test'
        attachment, = sent[0].iter_attachments()
        assert attachment.get_filename() == pdf.name and attachment.get_payload(decode=True) == pdf.read_bytes()
        assert (gmail_folder/'email_send_report.csv').is_file()
        template.destroy()
        result['oauth_only_gmail_ui'] = True

        (gmail_folder/'GDG-2099-0001.pdf').write_bytes(b'synthetic protected certificate')
        button(root, 'Preview Email Distribution').invoke()
        assert messages.pop() == 'Distribution Error' and len(sent) == 1
        result['oauth_only_gmail_ui_rejects_protected_name'] = True

        result['stage'] = 'offline_optional_event_fields'
        destination = directory / 'blank-event'
        destination.mkdir()
        entries[3].delete(0, 'end')
        entries[4].delete(0, 'end')
        entries[5].insert(0, 'Synthetic Gmail Test')
        button(root, 'Generate Single Certificate').invoke()
        assert not messages, messages
        assert {file.name for file in destination.iterdir()} == {
            'Synthetic Gmail Test.jpg', 'Synthetic Gmail Test.pdf',
        }
        result['offline_single_both_with_blank_event'] = True

        button(root, 'Back to mode selection').invoke()
        root.update_idletasks()
        assert root.state() == 'withdrawn' and chooser.state() == 'normal'
        result['offline_returned_to_chooser'] = True
        chooser.tk.call(chooser.protocol('WM_DELETE_WINDOW'))
        result['normal_closure'] = True

    class SmokeRoot(native_tk):
        def mainloop(self, *args):
            def exercise():
                try:
                    drive(self)
                except Exception as error:
                    errors.append(error)
                    self.destroy()
            self.after(80, exercise)
            super().mainloop(*args)

        def report_callback_exception(self, kind, value, trace):
            errors.append(value)
            self.destroy()

    replacements = (
        (tk, 'Tk', SmokeRoot),
        (tempfile, 'tempdir', str(directory)),
        (gui, 'select_output_directory', lambda *args: str(destination)),
        (gui, 'select_csv_file', lambda: str(csv)),
        (gui, 'select_certificates_folder', lambda: str(gmail_folder)),
        (gmail, 'get_gmail_service', lambda **kwargs: FakeGmail()),
        (gui, 'open_file', lambda path: previews.append(Path(path).resolve())),
        (gui, 'open_folder', lambda path: None),
        (gui.messagebox, 'showinfo', lambda *args, **kwargs: None),
        (gui.messagebox, 'showerror', lambda title, *args, **kwargs: messages.append(title)),
        (gui.messagebox, 'showwarning', lambda title, *args, **kwargs: messages.append(title)),
        (gui.messagebox, 'askyesno', lambda *args, **kwargs: True),
    )
    saved = [(owner, name, getattr(owner, name)) for owner, name, _ in replacements]
    try:
        for owner, name, replacement in replacements:
            setattr(owner, name, replacement)
        gui.setup_gui()
    finally:
        for owner, name, original in reversed(saved):
            setattr(owner, name, original)
    if errors:
        raise errors[0]
    assert result.get('normal_closure')


def run(output,gui_module=None):
    import socket
    def deny(*args,**kwargs):raise RuntimeError('Network is forbidden during offline smoke')
    root=Path(output)
    if not root.is_absolute():raise ValueError('External absolute smoke directory required')
    root.mkdir(mode=0o700,exist_ok=False)
    import legacyFilesystem
    network = [(socket.socket, 'connect'), (socket.socket, 'connect_ex'),
               (socket, 'create_connection'), (socket, 'getaddrinfo')]
    saved_network = [(owner, name, getattr(owner, name)) for owner, name in network]
    for owner, name in network:
        setattr(owner, name, deny)
    saved_folder,saved_home=legacyFilesystem._known_folder,legacyFilesystem.native_home
    saved_local=os.environ.get('LOCALAPPDATA')
    synthetic=root/'synthetic-local-app-data'
    legacyFilesystem._known_folder=lambda identifier:synthetic
    legacyFilesystem.native_home=lambda:root/'synthetic-home'
    os.environ['LOCALAPPDATA']=str(synthetic)
    result={'frozen':bool(getattr(sys,'frozen',False)),'network':'blocked','status':'failed',
            'stage':'desktop_navigation'}
    watchdog = Timer(SMOKE_TIMEOUT, _timeout, (root, result))
    watchdog.daemon = True
    watchdog.start()
    try:
        import tkinter as tk
        import certificateEditor as editor
        import certificateDistribution as gmail
        import driveUpload
        from legacyDistributionGuard import check_legacy,LegacyGuardError
        from distributionJournal import DistributionJournal
        from officialProfile import require_source_runtime,OfficialRenderError
        from PIL import Image,PdfParser
        if result['frozen']:
            result['stage']='frozen_oauth_paths'
            _check_frozen_auth(root, synthetic, gmail, driveUpload, gui_module, result)
        else:
            config=synthetic/'GDGoC-BME'/'CertificateGenerator'/'GoogleOAuth'/'config'/'client_secret.json'
            config.parent.mkdir(parents=True)
            config.write_text('{}', encoding='utf-8')
        result['stage']='desktop_navigation'
        if gui_module is None:
            window=tk.Tk();window.withdraw();window.update_idletasks();window.destroy()
            editor.edit_certificate('template_certificate_no_line.jpg',['Offline Synthetic'],
                'Synthetic Workshop','28/11/2026',editor.name_font_path,editor.regular_font_path,str(root),output_format='Both')
        else:
            _exercise_widgets(gui_module, root, result)
        result['tk_startup']=True
        result['stage']='certificate_outputs'
        jpg=next(root.glob('*.jpg'));pdf=next(root.glob('*.pdf'))
        with Image.open(jpg) as image:result['jpg_dimensions']=list(image.size)
        with PdfParser.PdfParser(filename=str(pdf)) as parsed:
            from io import BytesIO
            result['pdf_pages']=len(parsed.pages);page=parsed.read_indirect(parsed.pages[0])
            result['pdf_media_box']=list(page[b'MediaBox'])
            embedded=parsed.read_indirect(page[b'Resources'][b'XObject'][b'image'])
            with Image.open(BytesIO(embedded.buf)) as image:result['pdf_dimensions']=list(image.size)
        if result['jpg_dimensions']!=[3508,2480] or result['pdf_dimensions']!=[3508,2480]:raise ValueError()
        result['stage']='legacy_distribution'
        journal=synthetic/'GDGoC-BME'/'CertificateGenerator'/'recovery.sqlite3'
        DistributionJournal(journal)
        check_legacy(jpg)
        result['synthetic_inventory']=True
        class FakeGmail:
            def users(self):return self
            def messages(self):return self
            def send(self,**kwargs):return self
            def execute(self):return {'id':'synthetic-offline-message'}
        result['mocked_gmail_attachment']=gmail.send_email_with_attachment(FakeGmail(),'synthetic@example.com','Synthetic','Offline smoke',str(pdf))=='synthetic-offline-message'
        result['legacy_drive_import']=callable(driveUpload.Upload)
        protected=root/'GDG-2099-0001.pdf'
        protected.write_bytes(b'synthetic official filename')
        try:gmail.send_email_with_attachment(FakeGmail(),'synthetic@example.com','Synthetic','Offline smoke',str(protected))
        except LegacyGuardError:result['gmail_guard']=True
        authenticate=driveUpload.Authenticate
        driveUpload.Authenticate=deny
        try:
            try:driveUpload.Upload(str(root/'GDG-2099-0002.pdf'),'Synthetic')
            except LegacyGuardError:result['drive_guard']=True
        finally:driveUpload.Authenticate=authenticate
        if not all(result.get(key) for key in ('mocked_gmail_attachment','legacy_drive_import','gmail_guard','drive_guard')):
            raise ValueError()
        try:require_source_runtime();result['official_available']=True
        except OfficialRenderError as error:result.update(official_available=False,official_reason=error.code)
        if result['frozen'] and result.get('official_reason') != 'official_frozen_build_unavailable':
            raise ValueError('Frozen renderer accepted Official source runtime')
        result.update(status='passed', stage='complete')
    except Exception as error:
        result['error_type']=type(error).__name__  # Never raw bodies/paths/credentials.
    finally:
        watchdog.cancel()
        legacyFilesystem._known_folder,legacyFilesystem.native_home=saved_folder,saved_home
        if saved_local is None:os.environ.pop('LOCALAPPDATA',None)
        else:os.environ['LOCALAPPDATA']=saved_local
        for owner, name, original in saved_network:
            setattr(owner, name, original)
    _write_report(root, result)
    return 0 if result['status'] == 'passed' else 1
