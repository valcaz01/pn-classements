import sys
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

SERVER = Path(__file__).resolve().parents[1] / "serveur"
sys.path.insert(0, str(SERVER))
from rangs_flash import parse_flash, rank


def parse(title, description, body):
    doc = BeautifulSoup('<div class="content">'+body+'</div>', 'html.parser')
    return parse_flash(title, description, doc.div)


def header(title):
    return '<div>POLICE NATIONALE · FLASH GRADE</div><div>'+title+'</div>'


def cells(**fields):
    return ''.join(f'<div><b>{k}</b><br>{v}</div>' for k, v in fields.items())


class RangsTests(unittest.TestCase):
    def test_pn(self):
        for expected, titles in [
            ('Gradé débutant', ['Brigadier', 'Brigadière-cheffe', 'Brigadier chef']),
            ('Gradé intermédiaire', ['Major', 'Lieutenant', 'Lieutenante']),
            ('Gradé confirmé', ['Capitaine', 'Commandante']),
            ('Haut gradé', ['Commissaire adjoint', 'Commissaire adjointe', 'Commissaire']),
            ('Supervision', ['Superviseur', 'Superviseuse']),
            ('Direction', ['Directeur technique', 'Directrice adjointe', 'Directrice']),
            ('Civil', ['civil', 'Civile']), ('Gardien de la paix', ['Gardienne de la paix']),
            ('Cadet', ['Cadette']), ('Policier adjoint', ['Policier adjoint']), ('Recrue', ['Recrue'])
        ]:
            for name in titles:
                self.assertEqual(rank(name), expected, name)
        self.assertEqual(rank('Commissaire probablement'), '')
        self.assertEqual(rank('Capitaine', 'IGPN'), '')
        self.assertEqual(rank('Major', 'Autre'), '')

    def test_specialties(self):
        tiers = ['Gradé débutant', 'Gradé intermédiaire', 'Gradé confirmé', 'Haut gradé']
        for domain in ['Animation', 'IGPN']:
            for i, roman in enumerate('I II III IV V VI VII VIII'.split()):
                self.assertEqual(rank('Palier ' + roman, domain), tiers[i // 2])
            self.assertEqual(rank('Palier IX', domain), '')


class FlashTests(unittest.TestCase):
    def test_promotion(self):
        title = 'xx_Demo_xx passe Major (0)'
        body = header(title) + '<p>Notation hebdomadaire du 19 au 25</p><div>Changement de grade !</div>'
        body += cells(Gradé='<a href="/u6">xx_Demo_xx</a>', Résultat='Brigadier-chef → Major')
        self.assertEqual(parse(title, 'Changement de grade !', body), dict(
            pseudo='xx_Demo_xx', domain='PN', grade='Major', previous='Brigadier-chef', kind='up', pole=''))

    def test_internal_grade_not_new_rank(self):
        title = 'Jo passe Commandant (4)'
        info = parse(title, 'Changement de grade !', header(title)+cells(Résultat='Capitaine → Commandant'))
        self.assertEqual(rank(info['grade']), rank(info['previous']))

    def test_decrease_with_pole(self):
        title = 'L-Test retourne Lieutenant (29,5)'
        body = header(title) + cells(Gradé='L-Test', Résultat='Capitaine → Lieutenant · Pôle Opération')
        info = parse(title, 'Perte de grade !', body)
        self.assertEqual((info['kind'], info['previous'], info['grade'], info['pole']),
                         ('down', 'Capitaine', 'Lieutenant', 'Opération'))

    def test_signed_score_alone_is_not_change(self):
        for verb in ['passe', 'retourne']:
            title = f'.:Test:. {verb} Commissaire (1 234,5)'
            body = header(title)+cells(Gradé='.:Test:.', Résultat='Commissaire')
            body += '<b>Commentaire de la Supervision</b>'+cells(Pôle='Formation', Résultat='Major → Commissaire')
            body += '<div>Perte de grade !</div>'
            info = parse(title, '', body)
            self.assertEqual((info['kind'], info['previous'], info['pole']), ('regular', '', ''))

    def test_purchase_uses_real_template(self):
        template = (SERVER / 'boutique_flash.html').read_text(encoding='utf-8')
        for previous in ('', 'Brigadier-chef'):
            title = 'Exemple passe Major (0)'
            desc = 'Achat d’un point d’évolution'
            values = dict(oid='test', title=title, name='Exemple', profile='/u7', reason=desc, points='0',
                          change='<div>Changement de grade !</div>' if previous else '',
                          result=(previous+' → ' if previous else '')+'Major')
            body = template
            for key, value in values.items():
                body = body.replace('{{'+key+'}}', value)
            info = parse(title, desc, body)
            self.assertEqual(info['previous'], previous)
            self.assertEqual(info['kind'], 'up' if previous else 'regular')

    def test_external_candidate_html(self):
        title = '.Exemple passe Capitaine (0)'
        body = header(title)+'<div>Candidature acceptée le 20/12/2026</div><div>NOUVEAU GRADÉ !</div>'
        body += '<div><span>Gradé</span><span><a href="/u6">.Exemple</a></span></div>'
        body += '<div><span>Grade</span><span>Capitaine</span></div><div><span>Pôle</span><span>Formation</span></div>'
        info = parse(title, 'Nouveau gradé !', body)
        self.assertEqual((info['kind'], info['pole'], info['previous']), ('entry', 'Formation', ''))

    def test_sanction_and_restoration(self):
        for verb, old, new, kind in [('retourne','Capitaine','Lieutenant','down'),
                                     ('passe','Lieutenant','Capitaine','up')]:
            title = f'Jo {verb} {new} (0)'
            body = ('<table><tr><td><b>POLICE NATIONALE · FLASH GRADE</b><br><b>'+title+
                    '</b></td></tr><tr><td>Résultat</td><td>'+old+' → '+new+'</td></tr></table>')
            self.assertEqual(parse(title, '', body)['kind'], kind)

    def test_resignation_table_and_manual(self):
        title = 'Jo retourne civil'
        table = ('<table><tr><td><b>POLICE NATIONALE · FLASH GRADE</b><br><b>'+title+
                 '</b></td></tr><tr><td>Membre</td><td><a href="/u4">Jo</a></td></tr>'
                 '<tr><td>Ancien grade</td><td>Major</td></tr><tr><td>Ancien pôle</td>'
                 '<td>Formation</td></tr></table>')
        manual = ('<div class="pn-retour-civil"><small>POLICE NATIONALE · FLASH GRADE</small><br>'
                  '<b>'+title+'</b><b>Démission · Retour à la vie civile</b>' +
                  cells(**{'Gradé':'Jo','Ancien grade':'Major','Nouveau grade':'Civil','Ancien pôle':'Formation'})+
                  '<b>Commentaire</b><div>Félicitations !</div></div>')
        for body in [table, manual]:
            self.assertEqual(parse(title, 'Retour civil · démission', body),
                             dict(pseudo='Jo', domain='PN', grade='Civil', previous='Major', kind='exit', pole='Formation'))
        info = parse(title, 'Perte de grade !', header(title) + cells(Résultat='Brigadier → civil'))
        self.assertEqual(info['previous'], 'Brigadier')

    def test_manual_without_previous(self):
        title = 'Jo passe Commissaire adjointe'
        body = header(title)+cells(**{'Nouveau grade':'Commissaire adjointe','Pôle':'Inspection'})
        info = parse(title, 'Changement de grade !', body)
        self.assertEqual((info['kind'], info['grade'], info['previous'], info['pole']),
                         ('manual', 'Commissaire adjointe', '', 'Inspection'))

    def test_explicit_change_with_unknown_origin(self):
        title = 'Grade passe Major (0)'
        body = header(title) + cells(Gradé='Grade', Résultat='Non renseigné → Major')
        info = parse(title, 'Changement de grade !', body)
        self.assertEqual((info['kind'], info['previous'], info['grade']), ('up', '', 'Major'))

    def test_nomination_special_layout(self):
        body = ('<div class="pn-nomination-supervision"><div><span>Police Nationale</span><img alt="Insigne">'
                '<div>Nomination à la supervision</div><div>Exemple_</div><div>Superviseur · Pôle Formation</div>'
                '</div><strong>Le mot de nomination</strong><div>Pôle Inspection</div></div>')
        info = parse('Exemple_ passe Superviseur', 'Nomination à la supervision', body)
        self.assertEqual(info['kind'], 'nomination')
        self.assertEqual(info['pole'], 'Formation')
        self.assertIsNone(parse('Jo passe Superviseur', 'Nomination à la supervision', body))

    def test_specialties(self):
        for label, domain in [('Animateur','Animation'),('Agent IGPN','IGPN')]:
            title = f'Jo · {label} · Palier VI (3 PE)'
            body = ('<div data-pn-special-flash="key"><div>POLICE NATIONALE · FLASH GRADE</div>'
                    '<h3>'+title+'</h3><p>Ancien grade → Major, Pôle Formation</p></div>')
            self.assertEqual(parse(title, '', body), dict(
                pseudo='Jo', domain=domain, grade='Palier VI', previous='', kind='special', pole=domain))

    def test_ignore_unrelated_or_contradictory_posts(self):
        title = 'Jo passe Major (0)'
        line = header(title)+cells(Gradé='Jo', Résultat='Brigadier-chef → Major')
        for t, body in [
            (title, '<blockquote>'+line+'</blockquote>'),
            (title, '<div class="quote">'+line+'</div>'),
            (title, '<p>Commentaire</p>'+line),
            ('Re: '+title, line), ('Zoé passe Major (0)', line),
            (title, header(title)+cells(Résultat='Capitaine → Lieutenant')),
            (title, header(title)+cells(Gradé='Zoé', Résultat='Brigadier-chef → Major')),
            ('Jo — notation de la Direction (10/10)', line), ('Jo passe Inconnu', header('Jo passe Inconnu')),
            (title, '<div>Jo passe Major (0)</div>'), (title, ''),
        ]:
            with self.subTest(t=t, body=body):
                self.assertIsNone(parse(t, '', body))


if __name__ == '__main__':
    unittest.main()
