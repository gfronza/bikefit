# BikeFit preset ranges (2D dynamic, side view, interior angles in degrees)

All three presets assume **hands on the hoods** and a steady, moderate effort. Each cell is labelled S, P or R:
- **S**: sourced. The range comes from verified-supported numbers.
- **P**: partly sourced. The range is anchored on verified numbers but uses an unsourced shift or extension.
- **R**: reasoned default. No source gives this range.

| Metric | road-endurance | road-aggressive | gravel | Confidence |
|---|---|---|---|---|
| Knee angle at BDC (hip–knee–ankle) | 138–148 (P) | 140–150 (S) | 140–150 (S, corrected) | medium (gravel: low) |
| Knee angle at TDC (interior) | 65–75 (S) | 65–75 (S) | 64–74 (P) | medium (gravel: low) |
| Hip angle at TDC, min (shoulder–hip–knee) | 55–72 (P) | 45–65 (P, corrected) | 55–75 (P) | medium / low / low |
| Torso angle (hip→shoulder vs horizontal, stroke mean) | 45–55 (S) | 30–45 (S) | 45–58 (R) | medium / medium / low |
| Shoulder angle (hip–shoulder–elbow, stroke mean) | 75–90 (P) | 85–100 (R) | 70–90 (R) | low, advisory |
| Elbow angle (shoulder–elbow–wrist, stroke mean) | 145–165 (S) | 140–160 (S) | 135–165 (R) | medium / medium / low, advisory |
| Ankle angle at BDC (knee–ankle–foot_index) | 110–125 (P) | 110–125 (P) | 110–125 (P) | medium, lower than knee |
| Ankle range (max − min over a stroke) | 20–30 (S) | 20–30 (S) | 20–30 (S) | high, informational |

No preset has a KOPS offset range. The KOPS offset is how far the knee is ahead (+) or behind (−) the pedal spindle at 3 o'clock, in mm. It's reported without a verdict until you add `kops: [min, max]` to a preset. Its accuracy depends on the camera distance and hip width (SPEC FR-11).

## Changes from the researched input

These follow the adversarial verdicts:
- **Knee at BDC, gravel: 137–147 → 140–150.** The fitters' source says to keep saddle height. Longer cranks and a saddle moved back both open the knee at BDC, not close it. The 137 floor also mixed in Millour's crank-BDC band, which does not match our definition (ankle farthest from hip).
- **Hip at TDC, aggressive: 45–58 → 45–65.** Burt gives 55–65 for road bikes. Torso 30–45 plus a thigh slope of about 15–20 gives about 45–65. The 45 floor is unsourced, because the Ozark blog can no longer be verified.
- **Elbow, gravel: 135–160 → 135–165.** The two reasons now point separately:
  - Lower bound 135 (unsourced): more elbow bend for control on rough ground. This is near Holliday's 90% HRmax mean of 137.
  - Upper bound 165 (unsourced, geometric reasoning): with flared bars, the side view inflates the projected interior angle.
- **Ankle at BDC, all presets: 110–125 is an envelope (the union of the source bands), not the overlap of the means ±1 SD.** The overlap is only about 114–118.

## Sources by metric

- **Knee at BDC**
  - Millour G, Duc S, Puel F, Bertucci W (2019). "Comparison of static and dynamic methods based on knee kinematics to determine optimal saddle height in cycling." Acta Bioeng Biomech 21(4):93–99. doi:10.37190/ABB-01428-2019-02, PMID 32022807. **2D dynamic**: 30–40° flexion at maximum extension.
  - Ferrer-Roca V et al. (2012). "Influence of saddle height on lower limb kinematics in well-trained cyclists: static vs. dynamic evaluation in bike fitting." J Strength Cond Res 26(11):3025–3029. doi:10.1519/JSC.0b013e318245c09d. **2D dynamic, 50 Hz.**
  - Peveler WW, Green JM (2011). J Strength Cond Res 25(3):629–633. doi:10.1519/JSC.0b013e3181d09e60. **Static goniometer.** Supports the open end for performance.
  - Endurance shift of −2° (unsourced): endurance riders tend to choose lower saddles. Holliday & Swart 2021 report self-selected 36±7° (static).
  - Gravel: Missel R (2022), "Do you need a gravel-specific bike fit?", Cycling Weekly. **Practitioner**: keep saddle height.
- **Knee at TDC**
  - Retül 110±3° flexion, via Pacocha M (2010), "Retül Fit System review", BikeRadar. **3D dynamic, secondary source.**
  - de Vey Mestdagh K (1998), Appl Ergon 29(5):325–334, PMID 9703347: no more than 115° flexion at TDC. **Static opinion**, cited via Ferrer-Roca et al. 2011 ISBS proceedings.
  - Corroboration: Jongerius N et al. (2022), J Biomech 138:111103, doi:10.1016/j.jbiomech.2022.111103. **3D**: peak flexion 112.7±4.3°, unaffected by trunk angle (under 1° change).
  - Gravel −1° (unsourced): about 2.5 mm longer cranks (Missel 2022). The geometric effect is about 0.4°, within noise.
- **Hip at TDC, min**
  - Burt P (2014), *Bike Fit*, Bloomsbury: 55–65° road, femur–greater trochanter–shoulder at TDC. **Static practitioner.** Cited via Holliday W, Swart J (2021), "Anthropometrics, flexibility and training history as determinants for bicycle configuration", Sports Med Health Sci 3(2):93–100, doi:10.1016/j.smhs.2021.02.007, Table 2.
  - Retül "Hip Angle Closed" 71° at back angle 52°. **3D, single MTB rider**, Velozine 2017 Retül report.
  - The upper extensions to 72 and 75, and the aggressive 45 floor, are unsourced. They come from torso angle plus a thigh slope of about 15–20°.
- **Torso**
  - Burt (2014): 45–55° recreational, 30–45° fast road, hoods.
  - Pruitt A, Matheny F (2006), *Andy Pruitt's Complete Medical Guide for Cyclists*: 40–50° fitness, 50–60° casual, 30–45° racing. **Static practitioner**, via Holliday & Swart 2021 Table 2.
  - Jongerius et al. 2022: 40° upright and 30° dropped on the hoods. **3D.**
  - Torger A, "Do-It-Yourself Bike Fit", torger.se. **Side video, no sources cited**: more upright than 55° is not suitable for drop bars.
  - Gravel (unsourced): Missel 2022 (about 1 cm shorter reach, about 1 cm higher bars) plus the Retül back-angle reference of 50–65 (Scoz RD et al. 2021, BMJ Open Sport Exerc Med 7:e001096, doi:10.1136/bmjsem-2021-001096, Table 2, **3D**). The top is capped at 58 because the bike still has drop bars.
- **Shoulder**
  - Swift P, Rinard D (2019), "Handlebar Adjustments and Hand Position in Bike Fitting", bikefit.com blog. **Practitioner**: about 90° for road and gravel, less when upright.
  - Retül hip–shoulder–elbow reference 60–70 (Scoz et al. 2021, **3D**). The paper applies it to mountain bikers.
  - Holliday & Swart 2021: "Shoulder: None to date". There is no published road range. The aggressive range has no primary source; MyVeloFit (2022) says only that its upper bound was raised, with no numbers.
- **Elbow**
  - Burt (2014): 20–30° flexion on the hoods (interior 150–160). **Static.**
  - Holliday & Swart 2021: 19±8° flexion. **Static inclinometer.**
  - Holliday W, Theo R, Fisher J, Swart J (2019/2023), "Cycling: joint kinematics and muscle activity during differing intensities", Sports Biomech 22(5):660–674, doi:10.1080/14763141.2019.1640279. **3D Vicon, stroke mean on hoods**: 31/36/43° flexion at 60/80/90% HRmax (interior 149/144/137).
- **Ankle at BDC.** Each value below has been converted to our angle (+~18° offset; for Bini & Hume, ~−21° from the pedal axis).
  - Scoz RD et al. (2021), "Validation of a 3D Camera System for Cycling Analysis", Sensors 21(13):4473, doi:10.3390/s21134473. Retül reference 90–100° (Table 2); measured 94.5±3.2° (Table 3). **3D.** Converted: about 108–118.
  - Holliday W (2019), PhD thesis, University of Cape Town: 94–100°. **3D Plug-in Gait.** Converted: about 106–123.
  - Bini RR, Hume P (2016), Human Movement 17(1):36–42, doi:10.1515/humo-2016-0005: 139° to the pedal axis. **2D dynamic.** Converted: about 112–124.
  - Millour G, Duc S, Ouvrard T, Segui D, Puel F, Bertucci W (2020), J Sci Cycling 9(1):25–32, doi:10.28985/0620.jsc.03: 55.3±5.2°. **2D**; the angle convention is inferred. Converted: about 114–124. Note the corrected author list.
  - Burt 2014 (5–15° plantarflexion) and de Vey Mestdagh 1998 (13°) are corroboration only, via Holliday & Swart 2021 Table 2.
- **Ankle range**
  - Scoz et al. 2021 Sensors: Retül reference 20–30 (Table 2); measured 22.8±3.0 (Table 3). **3D.**
  - Ericson MO, Nisell R, Németh G (1988), JOSPT 9(8):273–278, doi:10.2519/jospt.1988.9.8.273: range of motion 24°. **2D cine.**
  - Envelope only: Yum H et al. 2021, BMC Musculoskelet Disord 22:1044, doi:10.1186/s12891-021-04905-2: 26.9±10.5° in non-cyclists.

## Caveats

**Static vs dynamic**
- Static goniometer targets read about 8° less flexed at the knee at BDC than pedalling: Millour 2019; Bini & Hume 2016 (8.2±5.3°); Farrell et al. 2003, Knee 10(1):103–109 (3D). Never use Holmes 25–35° flexion (145–155 interior) directly. Use the dynamic 30–40° flexion (140–150).
- The ankle at BDC is about 8.5° more plantarflexed when pedalling than in a static pose (Bini & Hume 2016).
- Static elbow figures are 10–20° straighter than 3D dynamic stroke means. Part of that gap may be a shoulder-marker artifact (Holliday et al. 2017, Eur J Sport Sci 17(9):1129–1142, doi:10.1080/17461391.2017.1351580), so a 2D reading may sit between the two.
- Torso and elbow both close a few degrees as effort rises. Capture at a steady moderate effort.

**BDC definition**
- The knee BDC bands assume BDC = ankle farthest from hip, which is about maximum knee extension.
- If the code instead uses the frame where the pedal or toe is lowest, lower the knee BDC bands by about 3° (Millour 2019: crank BDC 33–43° flexion).

**2D vs 3D**
- For the knee at BDC, 2D under-reads flexion by about 2.2° compared with 3D (Fonda B, Sarabon N, Li F-X 2014, J Sports Sci 32(10):940–946, doi:10.1080/02640414.2013.868919). So 2D interior angles read about 2° more open than Retül or 3D values. The knee norms above are already 2D, so no correction is applied. Retül-anchored values (knee at TDC, the shoulder reference) may read about 2° more open in our tool. That figure is unpublished outside the knee at BDC.
- Holliday's 3D "clinical" shoulder angles (103–112, referenced to the thoracic spine) and pelvis-based hip flexion (77±5 static, about 122 in 3D) are **not comparable** with our chord-based metrics. Do not mix them in.
- No 2D-vs-3D correction exists for the upper body.
- Flared or wide gravel bars move the elbow and upper arm out of the image plane. The projected elbow angle then reads straighter, and the shoulder angle is distorted. Treat shoulder and elbow as advisory, not pass/fail (Empfield, Slowtwitch 2012: upper-body angles are "highly fungible").
- MediaPipe's hip landmark sits near the joint centre, not the greater trochanter used by Burt and Retül. Expect an offset of a few degrees in hip, torso and knee values. The size is unquantified.
- Markerless ankle error is large: OpenCap vs Vicon in cycling gave about 11–12° RMSE (Kakavand et al., arXiv:2409.03766). Give ankle verdicts lower confidence than knee verdicts.

**Hand position**
- The drops close torso and hip angles by roughly 5–10°. This comes from a low-authority chart and is unsourced as a precise figure.
- Either require hoods or tag the hand position in the capture.

**Ankle convention (toe = MediaPipe foot_index)**
- Our angle ≈ anatomical ankle angle (neutral 90°) + ~18°, because the ankle→toe-tip line points about 13–23° below the foot line. So neutral reads about 108°, and each 1° of plantarflexion adds 1°. This offset is unsourced, ±5°.
- Calibrate the offset per rider from a standing frame with the foot flat and the shin vertical: offset = measured angle − 90°.
- Ankle range needs no conversion, because the constant offset cancels in max − min. Landmark jitter does inflate the raw range, so low-pass filter the angle series or use the 5th–95th percentile per stroke before comparing with 20–30.
- No source separates ankle values by preset, so all three presets share one range. A large range is not a fault by itself (García-López et al. 2016).

**Unverified or weak inputs**
- The Retül 110±3 and 37±3 figures come from a 2010 BikeRadar review, not a Retül publication.
- de Vey Mestdagh is cited second-hand and is opinion.
- Burt 2014 and Pruitt 2006 are cited via Holliday & Swart 2021; the books were not read.
- The Competitive Cyclist gravel stack/reach figures are unverified.
- The Ozark 45° hip floor cannot be verified (the domain is dead).
- No gravel-specific angle data exists in the literature. Every gravel adjustment above is a labelled reasoned default.

---

Researched 2026-12-13 for SPEC OQ-5. Every range was checked against its cited source by a second, independent pass; ranges it could not support were corrected as listed above.
