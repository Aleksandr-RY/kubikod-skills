# Stage 2A · Strict-front A-pose sheet — the workhorse

**Model:** GPT Image 2 in Tripo3D Agentic Canvas. See `references/images.md` for the request format.
**Resolution:** the largest the tool gives, ideally 2048 px on the long side (if the tool gives less, e.g. 1024×1536, use it as is, never upscale)
**Aspect:** portrait 2:3 for a single full-body view (the figure in A-pose is ~0.66 wide to tall, so portrait gives ~50 % more pixels per height than a square); 1:1 is acceptable
**Reference:** the user's input character image

## Prompt skeleton

```
A clean character reference sheet of {CHARACTER_DESCRIPTION}, full body visible from head to toe, standing in a relaxed A-pose. STRICT FRONT VIEW — the character faces the camera directly, dead-on, NO three-quarter angle, NO rotation, NO tilt of the body. Both shoulders fully visible at equal width. Both feet equally visible at equal angle. Eyes look directly at the camera. Camera at eye-level, perfectly orthographic-style framing, zero perspective distortion. Arms angled ~45° down-and-out from the torso (A-pose), elbows very slightly bent, palms facing the thighs (inward), thumbs pointing forward, fingers relaxed, straight and slightly apart. Knees very slightly bent. Legs shoulder-width apart, weight evenly distributed on both feet, toes pointing forward at the camera. Pure white background (#FFFFFF), no shadow on the ground, no ground plane visible. Neutral diffuse studio lighting — soft and even, no rim light, no key light from the side, no cinematic mood lighting, no colored gels. Keep the character's identity, face, silhouette, proportions, color palette, materials and signature items from the reference image. Preserve face identity. Do NOT copy drawing mistakes from the reference — apply every item of the FIXES list. {FIXES} Sharp focus on the entire silhouette from head to toe. Reference-grade clarity for 3D modeling at 2K resolution.
```

## Substitution rules

- `{CHARACTER_DESCRIPTION}` — built during intake. Always include: gender presentation (if obvious), apparent age, art style (realistic / stylized / anime / cel-shaded), key wardrobe items, key accessories, color palette.

## Negatives (append per model syntax)

```
no three-quarter view, no 3/4 angle, no body rotation, no body twist, no contrapposto, no hero pose, no dynamic pose, no action shot, no looking away from camera, no closed eyes, no head tilt, no shoulder tilt, no asymmetric stance, no foreshortening, no perspective distortion, no environment, no background props, no shadow on the ground, no rim lighting, no cinematic mood lighting, no motion blur, no depth of field, no cropped limbs, no missing parts, no duplicate limbs
```

## Quality checklist before passing to Stage 2B

- [ ] STRICT FRONT — both shoulders equal width, both feet equal angle, head facing camera
- [ ] Full body visible — head to toe, no part cut off
- [ ] Genuinely A-pose (arms NOT at T-pose 90°, NOT down at sides, ~45° angle)
- [ ] Palms facing the thighs, thumbs forward (NOT palms to camera: a twisted forearm breaks animation), fingers slightly apart
- [ ] Toes pointing forward at camera (NOT angled outward)
- [ ] White background with no shadow gradient
- [ ] No background elements, no floor, no props in the scene that weren't on the source
- [ ] Character matches the source image — same face, same outfit, same accessories
- [ ] Sharp focus across the entire body at 2K
- [ ] If the model returns 3/4, retry with stronger STRICT FRONT language. Switching to the other available tool is fine. If after 3 attempts no model holds strict front, take the closest result, fix it by an edit request (attach it as the edit target, describe only the rotation), and record it in REPORT — do not ask the user, DO NOT ship a 3/4 sheet.
