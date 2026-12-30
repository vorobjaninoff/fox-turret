# I built a turret that sprays foxes (and not my dogs)

> DRAFT. `[TODO: …]` marks things to fill in or check before publishing.

![28 Dec, 14:27: a fox on the garden wall in broad daylight. 0.85 s after the turret decides, the water hits it](img/hit_daylight.gif)

*28 Dec, 14:27. A fox on the garden wall in broad daylight, 0.85 s from "that's a fox" to water.*

At 05:42 on a December morning a fox jumped off my garden wall onto the gravel by the back fence. Two
seconds later a jet of cold water hit it, and it was gone.

![The second hit, step by step: what the model saw and what the turret decided](img/second_hit_sheet.jpg)

That was the second hit. The first was the day before. This post is about how a non-engineer with a
soldering iron, a gaming PC and an AI coding assistant got there.

The camera has been watching the garden around the clock since 2 December, and the turret has been
shooting since the 13th. In those two and a half weeks: **19 shots. 14 foxes, 2 wicker baskets,
my own dog twice, and me once.** I crouched in the garden in a hooded jacket with a backpack, and
the model decided my hood was a fox. Details below.

It took about two months on the calendar, but most of that was waiting: collecting footage, waiting for
foxes, waiting for parts. The actual hands-on work was a weekend or two: a day to build the electronics
box, half a day for the turret, and evenings for the rest.

## How it started

We live in Hove, on the south coast of England, which is proper urban-fox country. The foxes here grew
up among people and nothing in town hunts them. There are bins, compost heaps and neighbours who feed
them on purpose, so they're not much afraid of anyone. They come into our garden every night, and
sometimes in broad daylight.

Now, I like foxes in general. They're cute, alright. Look at this curious devil:

<p>
  <img src="img/curious_3.jpg" width="32%" alt="Fox on the garden path, head tilted at the camera">
  <img src="img/curious_1.jpg" width="32%" alt="Fox coming closer to the camera">
  <img src="img/curious_2.jpg" width="32%" alt="Fox nose pressed right against the camera lens">
</p>

But then came the first strike:

![Fox chewing my slipper](img/slipper_chew.jpg)

And then the final straw:

![Fox peeing on a slipper](img/slipper_pee.jpg)

Yes, a slipper. Again. The next evening.

So I declared war.

At first I considered a taller fence, but that's lame. Repellent sprays don't work. And a motion-activated
sprinkler... well, my neighbour kept forgetting about it and spraying himself.
Besides, it's always more fun to solve a problem with an unnecessarily complicated solution than with a
simple one, right?

The spec was settled very quickly:

- **Fully automated.** No app, no button. It watches, decides and shoots on its own, day and night.
- **Precise, not spray and pray.** Find the fox, aim at it, give it one short burst. A miss teaches a fox
  that the noise is harmless.
- **Can't shoot the dogs.** Meet Lusya and Archie, the residents. They are strictly not targets:

  <p>
    <img src="img/lusya.jpg" height="300" alt="Lusya, a Pomeranian in sunglasses wrapped in a red faux-fur blanket">
    <img src="img/archie.jpg" height="300" alt="Archie, a Pomeranian at a pub table next to a pint">
  </p>

  Inconveniently, they are also small, fluffy and red. From a camera on the wall at night, a spitz and
  a fox look surprisingly similar. The model agrees, see below.
- **Respect the borders.** Nothing goes over the wall. The neighbours' kids play right behind it.
- And, obviously, **never spray a person.**

There's one more rule, about trade-offs. A wet Pomeranian now and then is survivable. A turret that
lets real foxes go because it's being too careful is pointless.

## Hardware

![The turret on the wall: nozzle on the pan-tilt, the electronics box below](img/turret_overview.jpg)

The finished turret:

- **Eyes:** a Tapo 2K camera mounted high, seeing the whole yard and the tops of the walls. It has to
  be a **wired** camera. Battery cameras sleep between motion events and don't give a continuous video
  stream (RTSP), and the turret needs to watch every second.

  <img src="img/camera.jpg" width="40%" alt="The wired Tapo aiming camera on the wall">
- **Brain:** my desktop PC (RTX 5070 Ti) runs the model. A dedicated mini-PC would cost ~£300, and the
  desktop is on anyway. Its power bill is the honest downside.
- **Hands:** an ESP32 drives two DS3218 servos on a home-made plywood pan-tilt with a lazy-susan bearing.
  The tilt servo sits between the bracket ears, and the nozzle clamps straight onto the U-bracket. The
  hose loop behind it happens to balance the nozzle almost perfectly.

  <p>
    <img src="img/turret_front.jpg" width="48%" alt="Turret from the front: U-bracket, tilt servo, lazy-susan bearing on a plywood base">
    <img src="img/turret_side.jpg" width="48%" alt="Turret from the side: nozzle clamped on the bracket, hose looping behind">
  </p>
- **Water:** a 12 V normally-closed solenoid valve sits right at the garden tap under an insulated
  cover, switched by a MOSFET module. From there a hose runs up to a brass adjustable nozzle.

  <img src="img/valve.jpg" width="60%" alt="Brass solenoid valve on the garden tap, hose connectors on both sides">
- **Power:** 12 V over ~3 m of outdoor cable, then two buck converters. One gives 6 V for the servos,
  the other 5 V for the ESP32.
- **Housing:** everything lives in an IP67 box with a breather vent, silica gel and GX12 connectors.
  Each servo gets a 3-pin plug (power, ground, signal), and the valve and the power input get
  2-pin ones.

  <p>
    <img src="img/box_open.jpg" width="48%" alt="Inside the box: buck converter on top, ESP32 on a screw-terminal board, MOSFET module on the right">
    <img src="img/box_connectors.jpg" width="48%" alt="GX12 connectors on the bottom of the box, with the temperature probe between them">
  </p>

How the pan-tilt carries the load. The weight goes through the lazy-susan bearing, not the pan servo's
shaft:

![Pan-tilt mount, side view](img/mount.svg)

Wiring inside the box:

![Wiring](img/wiring.svg)

Full spec table: [README](../README.md#specs). Parts list: [parts.md](parts.md).

## Teaching a model what a fox is

I started with an open-vocabulary YOLO model ("find a fox") on old camera clips. It found foxes, and it
also found foxes in my dogs, the cat, a brick, a garden Buddha and steam from the boiler flue.

So: our own model, our own data, in seven labelling rounds so far:

1. Pull frames with animals out of weeks of night footage.
2. Label them: fox / dog / person / cat. Claude did the labelling. All I did was swipe through the few
   doubtful frames it set aside for me.
3. Fine-tune YOLO. The current model is YOLO11m from COCO, ~11 ms per frame on the GPU.
4. **Judge it by visits, not by numbers.** Replay held-out nights and count fox visits that would have
   been fired on, and spitzes/people/cats that would have been fired on.

Lessons from this part:

- **mAP lies to you.** One model scored better on paper and fired at a black cat close to the camera.
  Retraining only helps if you add data about the specific mistake.
- **Resolution matters.** At 640×360 from above, a fox and a spitz are a few blurry pixels. Using the 2K
  stream (scaled to 1280×720) fixed that.
- **Single frames are noise.** Here's my model, fairly sure it's looking at foxes:

  <p>
    <img src="img/spitz_butt.jpg" width="24%" alt="Pomeranian's fluffy backside by a Buddha statue, labelled fox 0.90">
    <img src="img/spitz_stare.jpg" width="24%" alt="Pomeranian staring at the camera, labelled fox 0.84">
    <img src="img/spitz_stack.jpg" width="24%" alt="Two Pomeranians stacked on the path, labelled fox 0.78">
    <img src="img/me_fox.jpg" width="24%" alt="Me from behind, hood up, crouching in the garden, labelled fox 0.52">
  </p>

  From left to right: a fluffy backside (fox 0.90, the top "fox" score in two weeks of recordings), a
  fox that stares back, and a two-headed fox. All three are Pomeranians, under the garden lights at
  night. Each was "fox" only for a moment: over the whole visit, the same track was "dog" in 83–97 %
  of frames. So the decision has to be made per *animal*, over time.

  The fourth one is me, from behind, hood up, crouching by the grill: fox 0.52. That one did get
  water, because the model never once said "person". Since then the training set has people crouching
  with backpacks in it.

## Deciding to shoot

A tracker glues detections into tracks, one per animal. A track gets water only if all of this holds:

- mostly fox: dog votes ≤ 50 % (spitzes get 70 %+);
- "fox" for 1 s straight (a flicker of up to 0.5 s is forgiven);
- no person anywhere in the frame for 5 s;
- not born where a dog or cat was in the last 10 s. The model sometimes gives a sitting spitz two
  overlapping boxes, "dog" and "fox", and the tracker splits them into two animals;
- not in the **no-fire zone**. I marked it with a few points on the picture: tops of walls and
  everything beyond them. A fox on the wall isn't a target, because the water would land next door. In the second
  hit you can see it work: frame 1 is the same fox on the wall, ignored. Seconds later it jumped down
  and got wet;
- big boxes are ignored: a person walking past the camera, or IR glare;
- things that "sit there for 5 minutes" become *static places* (that's a brick, not a fox), where
  movement is required.

Every decision is logged with the reason: "confirming", "low confidence", "in zone", "person",
"dog nearby". When it doesn't fire, I can see why.

## Safety lives on the ESP32

The PC can freeze and Wi-Fi can drop mid-shot, so the board doesn't trust the PC:

- the valve closes after 2 s at most, on its own hardware timer;
- 5 s cooldown between shots;
- no message from the PC for 5 s → valve closed, turret parks;
- ≤ +2 °C → no firing (a frozen valve can crack), and no working temperature sensor → no firing either;
- **firing sector:** I walked the jet along the walls with the water on and recorded, for each
  direction, the highest tilt at which water still lands on our side. That "pan → max tilt" table is
  compiled into the firmware. It can't be changed over Wi-Fi, only by reflashing. Point above it with
  the valve open, and the board closes the valve;
- it won't fire with the servos released, or in the first 0.5 s after it grabs them (the barrel sags
  when released and jerks back);
- firmware updates over Wi-Fi need a password, and the valve stays shut while flashing.

## Aiming

The camera is fixed, so aiming is a lookup: pixel → pan/tilt.

I calibrated with water, not with a laser. That way the arc of the jet is part of the calibration:

1. Open the valve.
2. Steer the jet from the phone until it lands somewhere on the lawn.
3. Tap that spot on the live frame.

31 points across the yard. Between them the turret fits a local plane through the 6 nearest points.
The test was a plant pot in five places: 5/5 hits on the first shot.

## Latency: where the time goes

Foxes hear the servos and the valve before the water arrives, so speed matters. I assumed the camera
stream was the problem (I'd guessed 1.5–2.5 s). Then I measured it with the jet itself:

1. Aim at a fixed spot.
2. Open the valve at a known moment.
3. Watch for the first frame with water in it.

| Stage | Time |
|---|---|
| Camera → PC (incl. the valve request) | **0.63 s** median (0.53–0.73) |
| Model | 0.011 s |
| Confidence builds up (fox walks into clearer view) | ~0.9 s, depends on the fox |
| Confirmation rule | 1.0 s |
| Decision → water, as of the hits | 0.96 s, of which 0.6 s was waiting for the servos to settle |

The last line was the easy win. Now the turret **pre-aims**: while the rule is still confirming, the
servos are already engaged and follow the fox without water. If the fox isn't confirmed, the turret
quietly parks. On live foxes decision → water is now 0.15–2 s, median ~0.8 s. Most of what's left is the turret
waiting for the fox to stand still (see below).

Other things that helped:

- **Full servo speed.** 600 °/s is quieter than a slow move: a short whirr instead of a long whine.
- **Fire only at a fox that's standing still and visible right now.** With ~1.5 s of total delay,
  shooting at a running fox is a guaranteed miss. Frequent misses just teach foxes that the noise is
  harmless.

## Hits

The daylight hit from the top of the post (28 Dec, 14:27), seen from a low camera. The fox walks right
past the lens, and then leaves in a hurry:

<img src="img/hit_daylight_low.gif" width="70%" alt="The same daylight hit from a low camera: the fox walks right past the lens, then bolts across the garden">

Score for 14–29 Dec: **19 shots, 14 of them at foxes.** Every fox shot landed on or right next to
the fox, and it left the garden. Sometimes it comes back an hour later and gets another one.

The first two hits:

- **14 Dec, 16:37, dusk.** Fox at the far left fence, by a pot. A minute earlier the board had refused
  to fire because the servos had only just been engaged. The system confirmed the fox again on its own,
  and this time the water landed 0.86 s after confirmation.

  https://github.com/user-attachments/assets/180d6373-9407-4dc9-b747-7de8006d3178

- **15 Dec, 05:42.** The fox first sat on the right wall, inside the no-fire zone, and was ignored.
  Then it jumped down to the back wall, and the water came 0.96 s after confirmation.

  https://github.com/user-attachments/assets/d9e7bd31-28f1-4731-acba-9d5567f3acbd

Since then it has become routine:

![Two more hits: fox confirmed, water, water, fox gone](img/hits_gallery.jpg)

## Fails

Five of the 19 shots went to the wrong target. Plus the foxes that got away.

**A wicker basket, twice.** In daylight the model gives it "fox" 0.4–0.6. The tracker starts a new
track every second or two, so it never stays long enough to become a "static place".

![The turret attacks a wicker basket in daylight](img/fail_wicker.jpg)

**Lusya, twice.** A walking Pomeranian is a "dog". A crouching one, from above at night, is a fox 0.8
for long enough to outvote all the "dog" frames before it. Retraining fixed the night the model had
seen, but not a new one. So the next fix is a rule: a track that started out as a dog stays a dog.

![Lusya starts as a dog, crouches, becomes a fox and gets wet](img/fail_lyusya.jpg)

**Me, once.** See the hood above.

**The fox that got away.** The tracker kept losing it, and every new track has to be confirmed from
zero.

![The fox crosses the garden and is on the wall before any track is confirmed](img/fail_got_away.jpg)

**My own bug.** Right after a hit, the turret switched to a second track and sent "park" to the board
while the water was still on. Now the turret stays busy for 2.5 s after a shot.

![A hit, then the barrel swings home with the water still on](img/fail_park.jpg)

The firing sector on the board saved Lusya once: the turret tried eight times, and every time the
aim was clamped at the edge of the sector. The same sector also let one fox go, because it was
standing right at the edge.

## Building it with an AI assistant

I'm not an engineer. I can solder and use a multimeter. Without an AI assistant I wouldn't have built
this, or at least not this quickly. Most of the code, the firmware and the debugging was done with
Claude Code: I described what I wanted and made the calls, and it wrote the code and explained every
command. It ran the training and the evaluation, and it labelled frames for me to check.
`[TODO: your own words here — what worked, what didn't]`

## What's next

- a short side-to-side sweep instead of a straight burst;
- leading a moving fox, now that latency is ~0.6 s instead of the 2 s I assumed;
- the "born a dog, stays a dog" rule for crouching Pomeranians;
- keep a track alive through short gaps, so a walking fox doesn't restart confirmation every second;
- a daylight session to re-measure the firing sector with the new nozzle;

Code and specs: `[TODO: repo link once public]`
