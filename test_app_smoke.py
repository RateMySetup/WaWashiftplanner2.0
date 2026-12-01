"""
Ladetest der App.

Faengt genau die Fehlerklasse, die den Deploy auf Streamlit Cloud gekippt
hat: Ein Paket-Upgrade oder eine entfernte Streamlit-API faellt hier auf,
bevor deployt wird - ohne echte Datenbank und ohne echte Zugangsdaten.

Firestore und die Credentials werden durch Attrappen ersetzt, Streamlit
laeuft im 'bare mode' (ohne 'streamlit run'), in dem die UI-Aufrufe
wirkungslos sind, aber trotzdem auf Existenz geprueft werden.

    python -m pytest test_app_smoke.py -v
"""
from pathlib import Path
import sys
import types
from unittest import mock

import pytest

streamlit = pytest.importorskip("streamlit", reason="Streamlit nicht installiert")
pytest.importorskip("twilio", reason="twilio nicht installiert")
pytest.importorskip("plotly", reason="plotly nicht installiert")
pytest.importorskip("pandas", reason="pandas nicht installiert")

GEHEIMNISSE = {
    'firebase': {'project_id': 'test-projekt'},
    'ADMIN_EMAIL': 'admin@test.de',
    'ADMIN_PASSWORD': 'geheim',
    'ADMIN_EMAIL_RECEIVER': 'empfang@test.de',
    'SMTP_SERVER': 'smtp.test.de',
    'SMTP_PORT': 587,
    'SMTP_USER': 'user@test.de',
    'SMTP_PASSWORD': 'pw',
    'ENABLE_SMS_REMINDER': 'false',
}


class FakeSecrets(dict):
    """st.secrets verhaelt sich wie ein Dict mit .get()."""
    def get(self, key, default=None):
        return super().get(key, default)


@pytest.fixture(scope="module")
def app():
    """Laedt streamlit_app mit Attrappen statt echter Datenbank."""
    fake_firestore = types.ModuleType('google.cloud.firestore')
    fake_firestore.Client = mock.MagicMock()
    fake_firestore.SERVER_TIMESTAMP = 'SERVER_TIMESTAMP'
    fake_firestore.DELETE_FIELD = 'DELETE_FIELD'
    sys.modules['google.cloud.firestore'] = fake_firestore

    with mock.patch.object(streamlit, 'secrets', FakeSecrets(GEHEIMNISSE)), \
         mock.patch('google.oauth2.service_account.Credentials.'
                    'from_service_account_info', return_value=mock.MagicMock()):
        import streamlit_app
        return streamlit_app


def test_app_laedt(app):
    """Der reine Import muss durchlaufen - sonst startet die App nicht."""
    assert app.VERSION


def test_alle_seiten_vorhanden(app):
    """Der Router in main() verweist auf diese Funktionen."""
    seiten = ['kalender_page', 'meine_buchungen_page', 'profil_page',
              'statistik_page', 'verwaltung_page', 'benutzer_page',
              'export_page', 'debug_page', 'handbuch_page',
              'impressum_page', 'vorlagen_page', 'login_page']
    for name in seiten:
        assert callable(getattr(app, name, None)), f"{name} fehlt"


def test_zentrale_funktionen_vorhanden(app):
    for name in ['main', 'inject_css', 'show_navigation', 'notify_pref',
                 'wants_sms', 'can_cancel', 'is_blocked', 'block_reason',
                 'get_pause_range', 'get_cancel_deadline_hours',
                 'get_session_timeout_minutes']:
        assert callable(getattr(app, name, None)), f"{name} fehlt"


def test_klassen_vorhanden(app):
    for name in ['WasserwachtDB', 'Mailer', 'TwilioSMS']:
        assert getattr(app, name, None) is not None, f"{name} fehlt"


def test_benachrichtigungen_altes_schema_wirkt(app):
    """Bestandsnutzer haben nur die Altfelder - die muessen greifen."""
    assert app.notify_pref({'email_notifications': True}, 'email', 'booking')
    assert not app.notify_pref({'email_notifications': False}, 'email', 'booking')


def test_benachrichtigungen_neues_schema_hat_vorrang(app):
    nutzer = {'email_notifications': True, 'email_notifications_booking': False}
    assert not app.notify_pref(nutzer, 'email', 'booking')


def test_sms_nur_mit_telefonnummer(app):
    assert not app.wants_sms({'sms_notifications_booking': True}, 'booking')
    assert app.wants_sms(
        {'phone': '0172123', 'sms_notifications_booking': True}, 'booking')


def test_wochenslots_vollstaendig(app):
    assert len(app.WEEKLY_SLOTS) == 3
    for slot in app.WEEKLY_SLOTS:
        assert {'day', 'day_name', 'start', 'end'} <= set(slot)


def test_streamlit_apis_vorhanden():
    """Von der App genutzte Streamlit-Aufrufe - faengt entfernte APIs."""
    benutzt = [
        'set_page_config', 'tabs', 'form', 'form_submit_button', 'rerun',
        'cache_resource', 'date_input', 'number_input', 'download_button',
        'metric', 'plotly_chart', 'text_input', 'text_area', 'selectbox',
        'checkbox', 'columns', 'expander', 'divider', 'caption', 'balloons',
        'stop', 'container', 'markdown', 'html', 'code', 'button', 'title', 'error',
        'success', 'warning', 'info', 'sidebar', 'session_state',
    ]
    fehlend = [name for name in benutzt if not hasattr(streamlit, name)]
    assert not fehlend, f"Streamlit kennt diese Aufrufe nicht mehr: {fehlend}"


def test_firestore_where_weiterhin_nutzbar():
    """Die App nutzt positionales where() an vielen Stellen."""
    from google.cloud import firestore as echtes_firestore
    if isinstance(echtes_firestore, types.ModuleType) and \
            not hasattr(echtes_firestore, 'Query'):
        pytest.skip("Firestore ist in diesem Lauf durch eine Attrappe ersetzt")
    assert hasattr(echtes_firestore, 'SERVER_TIMESTAMP')
    assert hasattr(echtes_firestore, 'DELETE_FIELD')


# ===== ANGEMELDET BLEIBEN =====

def test_cookie_funktionen_vorhanden(app):
    for name in ['get_cookie_manager', 'cookie_lesen', 'cookie_setzen',
                 'cookie_loeschen', 'get_remember_days',
                 'sitzung_aus_cookie_wiederherstellen']:
        assert callable(getattr(app, name, None)), f"{name} fehlt"


def test_datenbank_kann_dauersitzungen(app):
    for name in ['create_session', 'get_session_user', 'delete_session',
                 'delete_sessions_of_user']:
        assert callable(getattr(app.WasserwachtDB, name, None)), f"{name} fehlt"


def test_registrierung_liest_dokument_in_transaktion_als_snapshot(app, monkeypatch):
    """Regression: Transaction.get liefert einen Generator von Snapshots."""
    class Snapshot:
        exists = False

    class DocumentReference:
        def __init__(self, document_id):
            self.id = document_id
            self.read_transaction = None

        def get(self, transaction=None):
            self.read_transaction = transaction
            return Snapshot()

    class Collection:
        def document(self, document_id=None):
            return DocumentReference(document_id or 'new-user')

    class Transaction:
        def __init__(self):
            self.writes = []

        def get(self, _reference):
            yield Snapshot()

        def set(self, reference, data):
            self.writes.append((reference, data))

    class FirestoreClient:
        def __init__(self):
            self.tx = Transaction()

        def collection(self, _name):
            return Collection()

        def transaction(self):
            return self.tx

    monkeypatch.setattr(app.firestore, 'transactional', lambda fn: fn,
                        raising=False)
    datenbank = app.WasserwachtDB.__new__(app.WasserwachtDB)
    datenbank.db = FirestoreClient()
    monkeypatch.setattr(datenbank, 'get_user', lambda _email: None)

    erfolgreich, meldung = datenbank.create_user(
        'neu@example.org', 'Neu', '015100000000', 'sicheres-passwort')

    assert erfolgreich, meldung
    assert meldung == 'Registrierung erfolgreich'
    assert len(datenbank.db.tx.writes) == 2


def test_cookie_fehler_sperrt_niemanden_aus(app, monkeypatch):
    """Faellt das Cookie-Handling aus, muss der normale Login weiter gehen."""
    def kaputt(*a, **kw):
        raise RuntimeError("Komponente nicht erreichbar")
    monkeypatch.setattr(app, 'get_cookie_manager', kaputt)

    assert app.cookie_lesen('irgendwas') is None
    assert app.cookie_setzen('a', 'b', 30) is False
    assert app.cookie_loeschen('a') is False


def test_cookie_manager_ist_nicht_gecacht(app):
    """Regression: @st.cache_resource auf dem Cookie-Manager brach die App.

    Sein Konstruktor rendert eine Komponente. Streamlit verbietet Widgets in
    gecachten Funktionen und wirft CachedWidgetWarning - der Fehler trat auf,
    bevor sich ueberhaupt jemand anmelden konnte. Gecachte Funktionen sind
    keine gewoehnlichen Funktionen, sie tragen ein .clear().
    """
    assert not hasattr(app.get_cookie_manager, 'clear'), (
        "get_cookie_manager ist gecacht - der Konstruktor rendert aber eine "
        "Komponente. Cache entfernen.")


def test_keine_widgets_in_gecachten_funktionen():
    """Nur bekannte, widgetfreie Funktionen duerfen gecacht sein."""
    import pathlib
    import re

    quelle = (pathlib.Path(__file__).parent / 'streamlit_app.py').read_text(
        encoding='utf-8')
    gecacht = re.findall(
        r'@st\.cache_(?:resource|data)[^\n]*\ndef\s+(\w+)', quelle)

    # init_firestore erzeugt nur einen Datenbank-Client, kein UI-Element.
    erlaubt = {'init_firestore'}
    unerwartet = set(gecacht) - erlaubt
    assert not unerwartet, (
        f"Neu gecachte Funktionen pruefen, ob sie Streamlit-Elemente "
        f"erzeugen: {sorted(unerwartet)}")


# ===== VOM ADMIN GESPERRTE TERMINE =====

def test_sperr_funktionen_vorhanden(app):
    for name in ['get_blocked_dates', 'user_email_admin']:
        assert callable(getattr(app, name, None)), f"{name} fehlt"
    for name in ['get_blocked_dates', 'block_dates', 'unblock_date',
                 'set_booking_note']:
        assert callable(getattr(app.WasserwachtDB, name, None)), f"{name} fehlt"


def test_gesperrter_termin_ist_nicht_buchbar(app, monkeypatch):
    """Verhalten, nicht nur Existenz: die Sperrliste muss durchschlagen."""
    monkeypatch.setattr(app, 'get_blocked_dates',
                        lambda neu_laden=False: {"2026-10-13": "Bad geschlossen"})
    monkeypatch.setattr(app, 'get_pause_range', lambda: ("06-01", "09-14"))

    assert app.is_blocked("2026-10-13")
    assert app.block_reason("2026-10-13") == "Bad geschlossen"
    # Nachbartag bleibt frei
    assert not app.is_blocked("2026-10-14")
    assert app.block_reason("2026-10-14") is None


def test_ohne_sperrung_gelten_weiter_feiertag_und_pause(app, monkeypatch):
    monkeypatch.setattr(app, 'get_blocked_dates', lambda neu_laden=False: {})
    monkeypatch.setattr(app, 'get_pause_range', lambda: ("06-01", "09-14"))

    assert app.is_blocked("2026-12-25")
    assert app.block_reason("2026-12-25").startswith("Feiertag")
    assert app.is_blocked("2026-07-01")
    assert app.block_reason("2026-07-01") == "Saisonpause"


# ===== NEUE FUNKTIONEN =====

def test_datenschutzseite_vorhanden(app):
    assert callable(getattr(app, 'datenschutz_page', None))


def test_vertretung_und_bilanz_vorhanden(app):
    for name in ['saison_zeitraum', 'dienstdauer_stunden']:
        assert callable(getattr(app, name, None)), f"{name} fehlt"
    for name in ['set_replacement_wanted', 'takeover_booking']:
        assert callable(getattr(app.WasserwachtDB, name, None)), f"{name} fehlt"


def test_buchung_hat_transaktion_und_rueckfall(app):
    """Beide Wege muessen existieren - der Rueckfall traegt die Verfuegbarkeit."""
    for name in ['_buchung_transaktional', '_buchung_einfach']:
        assert callable(getattr(app.WasserwachtDB, name, None)), f"{name} fehlt"


def test_module_fuer_kalender_und_import_eingebunden(app):
    assert callable(getattr(app.ics, 'baue_ics', None))
    assert callable(getattr(app.nutzerimport, 'lies_nutzerliste', None))


def test_dienstdauer_ueber_die_app(app):
    assert app.dienstdauer_stunden({'slot_time': '17:00 - 20:00'}) == 3.0


def test_router_kennt_datenschutz():
    """Die Seite muss auch erreichbar sein, nicht nur existieren."""
    import pathlib
    quelle = (pathlib.Path(__file__).parent / 'streamlit_app.py').read_text(
        encoding='utf-8')
    assert "elif page == 'datenschutz':" in quelle
    assert "('datenschutz', " in quelle


# ===== STATISTIK =====

def test_statistikmodul_eingebunden(app):
    for name in ['rangliste', 'eintrag_von', 'abstand_nach_oben',
                 'saisons_in_daten', 'im_zeitraum', 'kennzahlen']:
        assert callable(getattr(app.stats, name, None)), f"{name} fehlt"


def test_rangliste_ueber_die_app(app):
    """Verhalten, nicht nur Existenz."""
    daten = [{'user_email': 'a@x.de', 'user_name': 'Anna',
              'slot_date': '2026-10-01', 'slot_time': '17:00 - 20:00'}] * 2
    daten.append({'user_email': 'b@x.de', 'user_name': 'Bert',
                  'slot_date': '2026-10-02', 'slot_time': '17:00 - 20:00'})
    liste = app.stats.rangliste(daten)
    assert liste[0]['name'] == 'Anna'
    assert liste[0]['platz'] == 1
    assert liste[0]['medaille'] == '🥇'


def test_stylesheet_wird_ueber_streamlit_html_eingebettet(app, monkeypatch):
    """CSS muss als HTML-Styleblock in Streamlit landen, nicht als Markdown.

    Auf mobilen Clients zeigte der Markdown-Pfad bei einem fehlgeschlagenen
    Frontend-Modul den gesamten CSS-Text sichtbar oberhalb des Logins.
    """
    eingebettet = []
    monkeypatch.setattr(app.st, 'html', eingebettet.append)
    monkeypatch.setattr(
        app.st, 'markdown',
        lambda *_args, **_kwargs: pytest.fail('Styles must not use markdown'),
    )

    app.inject_css(dark=True)

    assert len(eingebettet) == 1
    assert eingebettet[0].startswith('<style>')
    assert eingebettet[0].endswith('</style>')


@pytest.mark.parametrize('name', [
    '<style>.stApp{display:none}</style>',
    '<img src=x onerror="alert(1)">',
])
def test_schichtkarte_escaped_nutzerdaten(app, name):
    """Ein Name aus der Selbstregistrierung darf kein HTML in die Seite bringen.

    Die Karte geht mit unsafe_allow_html an st.markdown. Ein unescapeter
    Name mit <style> faerbte die Seite fuer alle, die die Woche ansehen.
    """
    karte = app.slot_karte_html(
        'Samstag', '06.12.2026', '10:00', '18:00', 'booked', '✅',
        f'✅ Gebucht von {name}',
    )
    assert '<style' not in karte
    assert '<img' not in karte
    assert app.html.escape(name, quote=True) in karte


def test_schichtkarte_escaped_alle_eingesetzten_werte(app):
    """Auch Sperrgrund, Tagesname und Zeiten kommen aus Admin-Einstellungen."""
    boese = '<b x="1">'
    karte = app.slot_karte_html(boese, boese, boese, boese, boese, boese, boese)
    assert '<b ' not in karte
    # 7 Werte, status_class steht zweimal in der Karte
    assert karte.count('&lt;b x=&quot;1&quot;&gt;') == 8


def test_schichtkarte_zeilenumbruch_beendet_den_html_block_nicht(app):
    """Eine Leerzeile beendet im Markdown den HTML-Block, der Rest wird Text."""
    karte = app.slot_karte_html(
        'Samstag', '06.12.2026', '10:00', '18:00', 'blocked', '🚫',
        '🚫 Blockiert (Sturm\n\nund Regen)',
    )
    assert 'Sturm und Regen' in karte
    assert '\n\n' not in karte


def _markdown_aufrufe():
    """Alle st.markdown(...)-Aufrufe in streamlit_app.py als AST-Knoten."""
    import ast

    baum = ast.parse(Path(__file__).with_name('streamlit_app.py').read_text())
    for knoten in ast.walk(baum):
        if (isinstance(knoten, ast.Call)
                and isinstance(knoten.func, ast.Attribute)
                and knoten.func.attr == 'markdown'
                and isinstance(knoten.func.value, ast.Name)
                and knoten.func.value.id == 'st'):
            yield knoten


def test_kein_style_oder_script_ueber_markdown():
    """<style> und <script> gehoeren nie in st.markdown.

    Auf mobilen Clients zeigte der Markdown-Pfad den CSS-Text sichtbar an
    (Fix d56a2df). Styles laufen nur ueber inject_css() und st.html().
    """
    import ast

    for aufruf in _markdown_aufrufe():
        for teil in ast.walk(aufruf):
            if isinstance(teil, ast.Constant) and isinstance(teil.value, str):
                text = teil.value.lower()
                assert '<style' not in text and '<script' not in text, (
                    f"streamlit_app.py:{aufruf.lineno}: <style>/<script> in st.markdown")


def test_unsafe_allow_html_nur_mit_escapter_schichtkarte():
    """unsafe_allow_html nur dort, wo jeder eingesetzte Wert escaped ist.

    Wer eine neue Stelle braucht, baut das HTML in einer Funktion mit
    html.escape() und nimmt sie hier auf - mit eigenem Test.
    """
    import ast

    erlaubt = {'slot_karte_html'}
    for aufruf in _markdown_aufrufe():
        unsicher = any(
            k.arg == 'unsafe_allow_html'
            and not (isinstance(k.value, ast.Constant) and k.value.value is False)
            for k in aufruf.keywords)
        if not unsicher:
            continue
        erstes = aufruf.args[0] if aufruf.args else None
        name = (erstes.func.id if isinstance(erstes, ast.Call)
                and isinstance(erstes.func, ast.Name) else None)
        assert name in erlaubt, (
            f"streamlit_app.py:{aufruf.lineno}: unsafe_allow_html ohne "
            f"escapende Bau-Funktion")


def test_seitentitel_liegt_unter_der_kopfleiste():
    """Streamlits Kopfleiste ist deckend; der Inhalt muss darunter beginnen.

    Mit padding-top 24px (mobil 16px) lag der Titel unter der 60px hohen
    Leiste - auf Handy und Desktop.
    """
    import re

    import core_styles
    import core_theme

    css = core_styles.build_css(core_theme.tokens(dark=True))
    kopf = core_theme.DESIGN['header_height']
    regeln = re.findall(
        r'\[data-testid="stMainBlockContainer"\]\s*\{([^}]*)\}', css)
    oben = [r for r in regeln if 'padding' in r]
    assert len(oben) == 2, "Desktop- und Mobil-Regel erwartet"
    for regel in oben:
        assert f'calc({kopf} +' in regel, regel


def test_stylesheet_fehler_legt_die_app_nicht_lahm(app, monkeypatch):
    """Ein veraltetes Modul im Speicher darf keinen Traceback zeigen.

    Genau das trat nach einem Code-Push auf: Streamlit Cloud lud das
    Hauptskript neu, behielt core_theme aber im alten Stand - die App war
    komplett unbedienbar, statt nur unformatiert zu sein.
    """
    class VeraltetesModul:
        def palette(self, dark=False):
            return {}
        # tokens() fehlt absichtlich - wie im alten Modulstand

    monkeypatch.setattr(app, 'theme', VeraltetesModul())
    app.inject_css(dark=True)   # darf nicht werfen


def test_keine_fest_verdrahteten_farben_in_der_app():
    """Farben gehoeren in core_theme, nicht in die Oberflaeche.

    Bis zuletzt trug streamlit_app.py eine eigene 15-Farben-Palette aus
    V8.1 und einen Theme-Umschalter mit fuenf festen Hexwerten. Beides ging
    am Tokensystem vorbei und sah im Dark Mode entsprechend fremd aus.
    """
    import pathlib
    import re

    quelle = (pathlib.Path(__file__).parent / 'streamlit_app.py').read_text(
        encoding='utf-8')
    treffer = re.findall(r'["\']#[0-9A-Fa-f]{3,8}["\']', quelle)
    assert not treffer, (
        f"Feste Farbwerte in streamlit_app.py: {sorted(set(treffer))} - "
        f"gehoeren nach core_theme")


def test_diagramme_folgen_der_palette(app):
    """Plotly folgt sonst Streamlits Theme aus config.toml.

    Das steht fest auf dunkel, waehrend die App umschaltbar ist - im Light
    Mode standen schwarze Diagramme auf heller Seite. Im Browser gesehen.
    """
    import plotly.express as px

    fig = app.diagramm_stil(px.bar(x=['a', 'b'], y=[1, 2]))
    farben = app.aktuelle_farben()
    assert fig.layout.paper_bgcolor == farben['bg_secondary']
    assert fig.layout.plot_bgcolor == farben['bg_secondary']
    assert fig.layout.font.color == farben['text_secondary']


def test_diagramme_werden_ohne_streamlit_theme_gezeichnet():
    """theme=None ist noetig, sonst legt Streamlit sein Theme obendrauf."""
    import pathlib
    import re

    quelle = (pathlib.Path(__file__).parent / 'streamlit_app.py').read_text(
        encoding='utf-8')
    for aufruf in re.findall(r'st\.plotly_chart\((?:[^()]|\([^()]*\))*\)', quelle):
        assert 'theme=None' in aufruf, f"ohne theme=None: {aufruf[:70]}"


def test_anmelde_cookie_wird_nicht_vor_einem_rerun_geschrieben():
    """Regression: 'Angemeldet bleiben' setzte nie ein Cookie.

    Die Cookie-Komponente schreibt erst, wenn sie im Browser gerendert
    wurde. Im Anmeldeformular folgte direkt danach ein st.rerun(), das den
    Durchlauf abbrach - der Auftrag erreichte den Browser nie. Serverseitig
    stimmte alles, im Browser fehlte das Cookie. Nur live zu finden.

    Der Schreibvorgang wird jetzt vorgemerkt und in main() ausgefuehrt.
    """
    import pathlib
    import re

    quelle = (pathlib.Path(__file__).parent / 'streamlit_app.py').read_text(
        encoding='utf-8')

    # Im Anmeldeformular darf nicht direkt geschrieben werden
    anmelde_block = quelle[quelle.index('def login_page'):
                           quelle.index('def logout')]
    assert 'cookie_setzen(' not in anmelde_block, (
        "login_page schreibt das Cookie direkt - vor dem rerun wirkungslos")
    assert 'cookie_spaeter_setzen(' in anmelde_block

    # In main() muss der Auftrag abgearbeitet werden
    main_block = quelle[quelle.index('def main():'):]
    assert 'ausstehenden_cookie_schreiben()' in main_block

    # Und danach darf in main() kein sofortiges rerun folgen
    nach_schreiben = main_block[main_block.index('ausstehenden_cookie_schreiben()'):]
    naechste_zeilen = nach_schreiben.split('\n')[1:6]
    assert not any(re.match(r'\s*st\.rerun\(\)', z) for z in naechste_zeilen), (
        "rerun direkt nach dem Schreiben macht es wieder wirkungslos")


def test_cookie_auftrag_wird_vorgemerkt_und_abgeraeumt(app, monkeypatch):
    """Der Auftrag darf nicht liegenbleiben und bei jedem Lauf erneut feuern."""
    geschrieben = []
    monkeypatch.setattr(app, 'cookie_setzen',
                        lambda name, wert, tage: geschrieben.append(name) or True)

    app.st.session_state.clear()
    app.cookie_spaeter_setzen('token123', 30)
    assert 'cookie_zu_setzen' in app.st.session_state

    app.ausstehenden_cookie_schreiben()
    assert geschrieben == [app.SESSION_COOKIE_NAME]
    assert 'cookie_zu_setzen' not in app.st.session_state

    # Zweiter Durchlauf schreibt nichts mehr
    app.ausstehenden_cookie_schreiben()
    assert len(geschrieben) == 1


def test_problem_melden_sendet_an_hermes_postfach(app):
    """Formular im Profil: gueltige Meldung geht als Mail raus und wird gespeichert."""
    from streamlit.testing.v1 import AppTest

    def seite():
        import sys
        from unittest import mock
        a = sys.modules['streamlit_app']
        import streamlit as st

        def gesendet(to, subject, body, **kw):
            st.session_state['mail'] = (to, subject, kw.get('reply_to'))
            return True, 'ok'
        with mock.patch.object(a.ww_db, 'feedback_times', return_value=[]), \
             mock.patch.object(a.ww_db, 'add_feedback', return_value=True), \
             mock.patch.object(a.mailer, 'send', gesendet):
            a.problem_melden({'id': 'u1', 'email': 'max@example.org', 'name': 'Max', 'role': 'user'})

    at = AppTest.from_function(seite).run()
    assert not at.exception
    at.text_area[0].input('Beim Buchen am Samstag kommt eine Fehlermeldung')
    at.button[0].click().run()
    assert not at.exception
    ziel, betreff, antwort = at.session_state['mail']
    assert ziel == 'mex100bot@gmail.com'
    assert betreff.startswith('[Feedback][WaWa] Fehler: Beim Buchen am Samstag')
    assert antwort == 'max@example.org'
    assert at.session_state['feedback_gesendet'].startswith('FB-')


def test_einstellungen_aus_zwischenspeicher(app):
    """Einstellungen: eine Abfrage fuer viele Zugriffe, set_setting wirkt sofort."""
    import core_cache
    core_cache.einstellungen.leeren()
    dok = mock.MagicMock(id='cancel_deadline_hours')
    dok.to_dict.return_value = {'value': 36}
    with mock.patch.object(app.ww_db, 'db') as fake_db:
        stream = fake_db.collection.return_value.stream
        stream.return_value = [dok]
        for _ in range(5):
            assert app.get_cancel_deadline_hours() == 36
        assert stream.call_count == 1

        dok.to_dict.return_value = {'value': 12}
        assert app.ww_db.set_setting('cancel_deadline_hours', 12)
        assert app.get_cancel_deadline_hours() == 12
        assert stream.call_count == 2
    core_cache.einstellungen.leeren()


def test_gesperrte_termine_aus_zwischenspeicher(app):
    """Gesperrte Termine: gecacht, Sperren/Entsperren leert den Speicher."""
    import core_cache
    core_cache.gesperrte_termine.leeren()
    dok = mock.MagicMock(id='2026-10-13')
    dok.to_dict.return_value = {'reason': 'Kirta'}
    with mock.patch.object(app.ww_db, 'db') as fake_db:
        stream = fake_db.collection.return_value.stream
        stream.return_value = [dok]
        assert app.ww_db.get_blocked_dates() == {'2026-10-13': 'Kirta'}
        assert app.ww_db.get_blocked_dates() == {'2026-10-13': 'Kirta'}
        assert stream.call_count == 1

        stream.return_value = []
        assert app.ww_db.unblock_date('2026-10-13')
        assert app.ww_db.get_blocked_dates() == {}
        assert stream.call_count == 2
    core_cache.gesperrte_termine.leeren()


def test_offene_freigaben_ohne_zweiten_vollscan(app):
    """Benutzerverwaltung: bereits geladene Nutzer werden wiederverwendet."""
    nutzer = [{'id': 'a', 'pending_approval': True, 'active': False},
              {'id': 'b', 'active': True}]
    with mock.patch.object(app.ww_db, 'db') as fake_db:
        assert [u['id'] for u in app.ww_db.get_pending_users(nutzer)] == ['a']
        assert fake_db.collection.call_count == 0


def test_produktion_ohne_datei_watcher():
    """Im Container pollt Streamlit keine Quelldateien (Deploy = Neustart)."""
    startskript = (Path(__file__).parent / 'startup.sh').read_text()
    assert '--server.fileWatcherType none' in startskript


def test_cookie_lesen_ohne_komponente(app, monkeypatch):
    """Erstaufbau: Lesen ueber st.context, ohne das Cookie-iframe zu laden."""
    erzeugt = []
    monkeypatch.setattr(app, 'get_cookie_manager',
                        lambda: erzeugt.append(1) or None)
    kontext = types.SimpleNamespace(
        cookies={app.SESSION_COOKIE_NAME: 'tok-123'})
    monkeypatch.setattr(app.st, 'context', kontext)
    assert app.cookie_lesen(app.SESSION_COOKIE_NAME) == 'tok-123'
    assert erzeugt == []


def test_ohne_cookie_reicht_ein_lauf(app, monkeypatch):
    """Kein Cookie: das Login erscheint sofort, ohne zweiten Durchlauf."""
    monkeypatch.setattr(app.st, 'context', types.SimpleNamespace(cookies={}))
    app.st.session_state.clear()
    assert app.sitzung_aus_cookie_wiederherstellen() is False
    assert app.st.session_state.get('cookie_geprueft') is True


def test_wiederhergestellte_sitzung_merkt_token(app, monkeypatch):
    """Das Token bleibt fuers Abmelden in derselben Sitzung greifbar."""
    monkeypatch.setattr(app.st, 'context', types.SimpleNamespace(
        cookies={app.SESSION_COOKIE_NAME: 'tok-456'}))
    monkeypatch.setattr(app.ww_db, 'get_session_user',
                        lambda token: {'id': 'u1', 'name': 'Test'})
    app.st.session_state.clear()
    assert app.sitzung_aus_cookie_wiederherstellen() is True
    assert app.st.session_state.get('sitzungs_token') == 'tok-456'
    app.st.session_state.clear()


def _registrierungs_db(app, index_existiert):
    """Datenbank-Attrappe mit dem echten Verhalten von google-cloud-firestore 2.29:
    Transaction.get(DocumentReference) liefert einen Generator, kein Dokument
    (Ursache des Fehlers „'generator' object has no attribute 'exists'“, 16.11.2026)."""
    db = mock.MagicMock()
    tx = mock.MagicMock()
    tx.get.side_effect = lambda ref, **kw: (s for s in [mock.MagicMock(exists=index_existiert)])
    db.transaction.return_value = tx
    index_ref = db.collection.return_value.document.return_value
    index_ref.get.return_value = mock.MagicMock(exists=index_existiert)
    w = app.WasserwachtDB.__new__(app.WasserwachtDB)
    w.db = db
    w.get_user = lambda email: None
    return w, tx


def test_registrierung_mit_firestore_transaktion(app):
    with mock.patch.object(app.firestore, 'transactional', lambda f: f, create=True):
        w, tx = _registrierungs_db(app, index_existiert=False)
        ok, msg = w.create_user('neu@test.de', 'Neu', '', 'Passwort123')
        assert (ok, msg) == (True, 'Registrierung erfolgreich')
        assert tx.set.call_count == 2          # Index-Dokument und Nutzer
        w, tx = _registrierungs_db(app, index_existiert=True)
        ok, msg = w.create_user('neu@test.de', 'Neu', '', 'Passwort123')
        assert (ok, msg) == (False, 'E-Mail bereits registriert')
        assert tx.set.call_count == 0


def test_feedback_mail_mit_bild_als_image_jpeg(app):
    """Bilder aus „Problem melden“ gehen als image/jpeg-Anhang an das Hermes-Postfach."""
    import email
    gesendet = []
    smtp = mock.MagicMock()
    smtp.__enter__.return_value.send_message.side_effect = lambda m: gesendet.append(m.as_bytes())
    m = app.Mailer.__new__(app.Mailer)
    m.server, m.port, m.user, m.pw, m.fromname = 'smtp.test', 587, 'u@test.de', 'pw', 'Dienstplan'
    fb = {'id': 'FB-20261117-ab12', 'art': 'bug', 'seite': 'anmeldung', 'text': 'Registrieren geht nicht',
          'version': '9.0', 'rolle': 'user', 'nutzer_id': 'u1', 'email': 'max@test.de', 'name': 'Max',
          'browser': 'x', 'zeit': '2026-11-17T10:00:00+01:00',
          'bilder': [('bild-1.jpg', b'\xff\xd8\xff\xe0JPEGDATEN', 'image/jpeg')]}
    with mock.patch.object(app.smtplib, 'SMTP', return_value=smtp), \
         mock.patch.object(app.st, 'secrets', FakeSecrets({})):
        ok, _ = m.send_feedback(fb)
    assert ok and len(gesendet) == 1
    msg = email.message_from_bytes(gesendet[0])
    teile = [(p.get_content_type(), p.get_filename()) for p in msg.walk() if p.get_filename()]
    assert teile == [('image/jpeg', 'bild-1.jpg')]
    assert 'bilder: 1 (bild-1.jpg)' in msg.get_payload()[0].get_payload(decode=True).decode()
