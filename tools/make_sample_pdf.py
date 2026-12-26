"""Generates a FICTITIOUS sample PDF to try the document agent (RAG).

Usage: python tools/make_sample_pdf.py
Creates web/samples/crypt-guide.pdf and examples/crypt-guide.pdf
"""

from pathlib import Path

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

ROOT = Path(__file__).resolve().parents[1]
styles = getSampleStyleSheet()
H1, H2, P = styles["Title"], styles["Heading2"], styles["BodyText"]

PAGES = [
    ("The Crypt of the Forgotten King", [
        ("A fictional campaign guide for 4 players of level 3 to 5. Sample document created to test a "
         "document agent: every name, place and number is made up."),
        ("<b>Overview.</b> Centuries ago, King Aldric III was buried with the Ash Crown in a sealed crypt "
         "north of the valley. Aldric died in the year 412 of the Age of Dusk, betrayed by his advisor. "
         "Now strange green lights rise from the ruins and the village's cattle turn up dead."),
        ("<b>Hook.</b> Burgomaster Tomas Brenn offers 500 gold coins to whoever finds out what is happening "
         "in the crypt and seals it again. He pays half up front if the adventurers swear an oath at the "
         "temple of Solenne."),
    ]),
    ("The village of Stonehollow", [
        ("Stonehollow is a mining village of about 300 souls. The crypt is a 3-day walk north along the "
         "Willow Road; on horseback it takes 2 days."),
        ("<b>The One-Eyed Boar tavern.</b> It is run by Mirela Oaks, a retired adventurer with a wooden leg. "
         "She sells rations for 5 silver pieces and rents rooms for 8 silver pieces a night. If the players "
         "buy her a round, she tells them her brother vanished near the crypt."),
        ("<b>The temple of Solenne.</b> Brother Calen sells holy water for 25 gold coins a flask and can "
         "cast <i>lesser restoration</i> for 40 gold coins."),
    ]),
    ("The crypt", [
        ("<b>Entrance.</b> The doors are sealed with three runes. They open when someone speaks the king's "
         "name aloud, or with a DC 15 Arcana check."),
        ("<b>The bone golem.</b> It guards the throne room. It is immune to poison and necrotic damage, but "
         "vulnerable to radiant damage. If someone rings the silver bell on the altar, the golem is stunned "
         "for 1 minute."),
        ("<b>The villain.</b> The necromancer Seris Vane, a descendant of the traitorous advisor, wants to "
         "wear the Ash Crown to raise an army of the dead before the next full moon, which comes in 10 days."),
    ]),
    ("Rewards and endings", [
        ("<b>The Ash Crown</b> (wondrous item, requires attunement). Grants +1 to Armor Class and resistance "
         "to necrotic damage, but its wearer cannot be healed by magic while wearing it."),
        ("<b>Crypt treasure.</b> 1,200 gold coins in ancient jewelry, a +1 longsword named Ember and two "
         "potions of greater healing."),
        ("<b>Possible endings.</b> If Seris Vane escapes, she returns as a recurring enemy. If she is "
         "defeated and the crown is returned to the sarcophagus, the valley is at peace and Tomas Brenn names "
         "the adventurers protectors of Stonehollow."),
    ]),
]

story = []
for i, (title, paragraphs) in enumerate(PAGES):
    story.append(Paragraph(title, H1 if i == 0 else H2))
    story.append(Spacer(1, 10))
    for text in paragraphs:
        story.append(Paragraph(text, P))
        story.append(Spacer(1, 8))
    if i < len(PAGES) - 1:
        story.append(PageBreak())

for out in (ROOT / "web" / "samples" / "crypt-guide.pdf", ROOT / "examples" / "crypt-guide.pdf"):
    out.parent.mkdir(exist_ok=True)
    SimpleDocTemplate(str(out), pagesize=LETTER, title="The Crypt of the Forgotten King (fictional)").build(list(story))
print("Sample PDF generated")
