# Draft Duel (Tabletop Simulator)

A two-player cube draft for Tabletop Simulator. Pick the cube at the table before you start:

- **LSV Cube** — [LSV's powered cube](https://cubecobra.com/cube/list/LSVCube) on CubeCobra.
- **MTGO Vintage Cube** — the latest [Magic Online Vintage Cube](https://www.mtgo.com/vintage-cube-cardlist)
  (each build reads MTGO's official list, so the Holiday edition arrives with the next rebuild).

## The format

Each pack, the starting player (S) and the other player (O) take turns like this:

| Step | Who | Pack | Action |
|---|---|---|---|
| 1 | S | draw 5 from the cube | take 1 |
| 2 | O | top up to 5 | take 1 |
| 3 | O | top up to 5 | take 1 |
| 4 | S | top up to 5 | take 1; the other 4 vanish |

The starting player alternates every pack. 24 packs gives each player 48 cards.

### Draft Duel 8P: an eight-player booster draft

A classic booster draft for one to four people at the four-player table, with **CPU drafters filling the
pod to eight**. Only the seats taken at Start Draft join in, spread evenly round the pod: four players
alternate with CPUs (White → CPU 1 → Red → CPU 2 → Green → CPU 3 → Blue → CPU 4, and back to White);
two players sit opposite each other with three CPUs between them each way. An empty seat sits out
entirely: no deck, no game, and nobody waits for it. Everyone opens a **15-card pack, takes 1 card and
passes it**: left for pack 1, right for pack 2, left again for pack 3, for 45 picks each. Pack 2 opens
only when every drafter has finished pack 1, as at a real table. Packs passed to you wait face-down
beside the one you're picking from.

CPUs don't play; they just make the draft feel real. Each takes its first two picks at random, then
sticks to those cards' colors (an artifact or colorless land among them leaves a color open for its next
picks). No bot ever passes the Power Nine, Sol Ring or Mana Crypt: it takes one whenever its pack has
one, and only passes one when the pack holds two. CPU packs are invisible to everyone, and what they
draft leaves the game. The draft needs a cube of at least 360 cards. After the draft, deck building and
play work as in the 4P save, for the players who drafted.

## Playing

1. The host loads **Draft Duel** from *Games → Save & Load*. Your opponent just joins the game.
2. One player sits at **White** and the other at **Red**. To change the cube, press **Cube: …**
   (bottom right) and choose one; either player can, until the draft starts. Then either of them
   presses **Start Draft**.
   To practise alone, leave a seat empty: a bot drafts random cards for any seat that is empty at Start Draft.
3. When it's your pick, your 5 pack cards are laid out large in front of you. Click **Draft** under
   the card you want (or right-click it → **Draft this card**). Your opponent sees only card backs.
4. Your picks go into a grid below the pack, invisible to your opponent. The 4 cards nobody drafts
   from each pack vanish from the table.
5. When the draft ends you switch to **deck building**: your deck sits in the middle of the table in
   columns by mana value (lands last), and your sideboard is a smaller area to your right; drag
   cards between them. Add basic lands with the land buttons in the bottom panel (left-click adds
   one, right-click removes one). The panel also shows your deck and sideboard counts.
6. When your deck is done (at least 40 cards), press **Ready to play**. Your deck becomes a face-down
   library on your right and your sideboard a pile beside it (hidden from your opponent). Once both
   players are ready, the libraries are shuffled, everyone draws 7, life counters are set to 20 and a
   random player is chosen to go first.
7. Hold **Alt** while hovering a card for a large preview. **Reset view** (bottom right) re-frames your camera.

If a private card ever shows up for your opponent, type `!hide` in chat to re-hide every private card.

Testing helpers (type in chat): `!draftauto 10` makes 10 random picks for you; `!draftdebug` prints
the table and zone geometry.

## Building and updating the cubes

```bash
uv run draft-duel --push
```

This downloads each cube's current list (CubeCobra for the LSV Cube, MTGO's official page for the
Vintage Cube), gets card data and images from Scryfall, renders the card sheets into `sheets/`, pushes
them to GitHub (Tabletop Simulator loads the images from there), and writes one save, **Draft Duel**,
to `dist/` and to your Tabletop Simulator Saves folder. (It writes **Draft Duel 4P** and
**Draft Duel 8P** too.)

`--cubes` picks which cubes the save offers; the first is on the table when it loads
(default `lsv,vintage`). Any CubeCobra cube works too: `--cubes lsv,vintage,cubecobra:<cube id>`.
To add a cube permanently, see [`knowledge/prompts/add-cube.md`](knowledge/prompts/add-cube.md).

## Development

```bash
uv sync
uv run pytest
```

The tests run the real in-game Lua against a mock of the Tabletop Simulator API, including a full
48-pick draft and a save/reload partway through. See `AGENTS.md` for the architecture.

### Skills registry

The repo doubles as a registry for Tabletop Simulator modding work, laid out like
[oracle/Fusion-Setup-Configuration-Registry](https://github.com/oracle/Fusion-Setup-Configuration-Registry):

| Folder | What's there |
| --- | --- |
| [`router/`](router/) | Where every change starts: classify it, route it, plan the in-game test. |
| [`mods/`](mods/) | Feature map of this mod: code, saved state and tests per feature. |
| [`shared/`](shared/) | Reusable patterns: card privacy, table layout, rules engine, tokens, images. |
| [`core/`](core/) | One TTS API area per skill, each with documented, ready-to-paste Lua samples. |
| [`knowledge/`](knowledge/) | What TTS really does (verified in game), API links, prompt templates. |
| [`schemas/`](schemas/), [`governance/`](governance/) | Contracts, standards, checklists, templates. |

[`SKILLS_TAXONOMY.md`](SKILLS_TAXONOMY.md) lists every skill and Lua sample.

Card images © Wizards of the Coast; card data from Scryfall and CubeCobra. This is an unofficial fan project.
