# Brainstorm: selling the WhatsApp business-in-a-box to content creators

Status: draft for human approval. No code yet.

## Decisions (from rounds 1-2)

| Question | Decision |
|---|---|
| First wedge | Instagram/Reels **product sellers** (clothes, jewellery, home food, skincare) who take orders in DMs and comments |
| Core pain | DM/comment orders are chaos: "price?" / "link?" replies, lost orders after a viral Reel |
| Stage | Idea only, near-zero budget |
| Validation | **Concierge MVP**: run the flow by hand for 5-10 creators (WhatsApp Business app + Google Sheet), then automate what hurts |
| Pricing | ₹499/month + small % per order (below the ₹999 floor in the original idea) |
| Access | A few creators known personally = design partners 1-5 |

| Sales motion sequence | Founder-led first, then content/referral loop once there is proof, agencies last (agreed in round 3) |
| Scope cut | No inventory or udhaar in the creator MVP (agreed in round 3) |
| Time available | Under 5 hours/week, so start with 2-3 design partners, not 5, and stagger their drops |
| What partners sell | Unknown / mixed. Interview before choosing the pitch |

Because of the 5-hour cap, read "5 design partners" below as "2-3 to start, grow to 5 by week 4". The week-6 check scales the same way: 2 of 3 partners paying for a second drop.

## Positioning

Not "a WhatsApp CRM". For this segment it is: **"Comment ORDER on my Reel, get the catalogue and a UPI link on WhatsApp, and I never lose an order."** This is the end state, not what the concierge test delivers (see below).

Their orders start in Instagram, not WhatsApp. So the product is an Instagram-to-WhatsApp order bridge for the first 90 days.

Proof metric to sell with: **orders captured per Reel** and **hours of DM replying saved per drop**.

## What the concierge test actually is (weeks 2-4)

We never get a commenter's phone number, so the manual path is: comment or DM on Instagram -> creator's reply/pinned comment with a `wa.me` link (prefilled text, e.g. "Hi, I want the blue kurta") -> buyer opens WhatsApp chat -> a human sends the catalogue and UPI link, confirms payment and logs the order in the sheet.

- **Who is the human:** you, as a linked device on the creator's WhatsApp Business account (or the creator with your script and sheet). Decide with each partner.
- **Time cost:** live replies are needed around each Reel drop. See open question 6.
- Automation (comment trigger, auto-catalogue, auto-reminders) comes only after we see which steps eat the most time.

## 90-day sales plan

| Weeks | Goal | What we do |
|---|---|---|
| 0-1 | 5 design partners | Ask the creators you know. Interview first (open question 5), then set up the `wa.me` flow. Free for the first drop, in return for weekly feedback and a before/after number (orders, time spent) |
| 2-4 | First ₹499 payments | Run the manual flow for their next 1-2 drops: catalogue message, UPI link, order sheet, reminders to unpaid orders. Charge ₹499 from the second drop so willingness to pay is tested early |
| 5-8 | Strangers pay | Turn partners' results into short Reel-style case studies (posted by them, not us). Add "Order on WhatsApp: powered by X" to their bio link as the referral loop. Start cold outreach to reach 10 paying creators |
| 9-12 | Repeatable outreach | Cold-outreach 100 sellers with "DM to order" in their bio. One pilot with a creator community or agency, only if the first 10 are happy |

**Outreach script (cold DM, 3 lines):** "Saw your last Reel got X comments asking for price. I'll set up a WhatsApp order link for your next drop and handle the replies and UPI links for you, free for the first drop. Want to try it on one product?"

**Kill / continue check at week 6** (about 5 design partners exist by then): fewer than 3 of the 5 paid for a second drop, or fewer than 2 cold creators agreed to pay, means the pain or price is wrong. Friends paying is weak evidence, so the stranger signal matters more. Stop and re-interview before building more.

## Considered and rejected (for now)

- **Creator-led D2C brands**: bigger tickets but a team-based sale against Shopify/Wati-type tools. Revisit after 10 solo sellers.
- **Info-product creators**: their pain is payments and renewals, not DM-order chaos, so they need a different product. Later, not never.
- **Micro-creators doing collabs**: lowest willingness to pay. Use as a referral channel later.
- **Creator agencies/communities first**: one deal can bring many creators, but only works with proof. Phase 4.
- **Build the bot first**: highest risk with no budget. Concierge shows the real workflow first.
- **Landing page + waitlist only**: signups are not payment.
- **Free + % only**: no commitment signal, and early revenue would be tiny.
- **₹999 flat**: likely too high for irregular creator income.

## Risks and open questions

1. **Taking a % per order.** If buyers pay the creator's UPI directly, we cannot take a cut. Options: payment links through a gateway that supports split/route payouts, or bill the % monthly from logged orders. Check regulatory limits on holding funds before promising a cut.
2. **Instagram comment-to-DM automation** needs Meta's Instagram messaging API and a professional account. Tools like ManyChat already do comment-to-DM, so our edge must be the India-specific parts: UPI, COD confirmation, address capture, variants. Verify competitors (Interakt, Wati, AiSensy, Zoko, ManyChat) before positioning.
3. **WhatsApp Business API** needs a verified business and a provider (BSP). Check current per-message pricing, since marketing messages cost money per send and can eat a ₹499 plan.
4. **Does ₹499 cover costs** after message fees and payment fees? Needs a quick unit-economics sheet before week 2.
5. **Do creators really lose money to DM chaos?** Confirm with 5 conversations before week 1 ends: how many orders did your last Reel bring, how many did you lose?
6. **Your time.** How many hours a week can you give to live concierge work around Reel drops? What do the creators you know sell, and at what volume per drop?

## Next step

Approve or edit this file. Then, per the agent-tree flow, the next phase is research (competitors, Meta API and pricing facts) followed by `plan.md` for the first 2 weeks of the concierge test.
