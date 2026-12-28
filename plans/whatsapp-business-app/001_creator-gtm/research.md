# Research: payments, competitors, WhatsApp and Instagram access

Researched Dec 2026 by two read-only researchers, merged here. **[U]** = not confirmed by a source from the last 12 months, sources conflict, or only press/vendor pages. Annotate freely: use `<!-- NOTE: -->`, `<!-- REJECT: -->`, `<!-- QUESTION: -->`.

## Headline findings

1. **No per-order cut on day one.** Gateway split products need the platform to have more than ₹40L turnover; an own payment aggregator licence needs ₹15 crore net worth. Only "buyer pays seller's own UPI, we invoice the seller monthly" is open to a solo founder.
2. **₹499 + cut pencils out only if message volume stays low.** About ₹27/seller/month in Meta fees in the low case, about ₹370-630 in the high case (LLM cost not included).
3. **The segment gap looks real but narrow.** No tool found covers Instagram comment -> WhatsApp -> variants, address, UPI link, COD confirmation, order log for non-Shopify sellers under ₹1,000. Cheap Instagram-only DM tools exist from ₹99-499.
4. **Meta may build this itself.** A "Meta Business Agent" message category started 1 Jul 2026; reports say Business AI will do UPI in chat [U].

## 1. Taking money: what a solo founder can do

| Option | Verdict | Why |
|---|---|---|
| Monthly invoicing (buyer pays seller's own UPI ID/QR; we bill % of logged orders or flat fee) | **Use this** | No licence, starts now. Free for sellers inside the small-merchant bucket (up to ₹1L/month via UPI QR) |
| Gateway split (Razorpay Route, Cashfree Easy Split) | Blocked for now | Razorpay Route requires platform turnover above ₹40L (GST-3B proof), tied to RBI PA rules of Sep 2025. Fees: Route 0.25% + gateway fees; Easy Split 0.2% + gateway fees. Cashfree applying the same gate to Easy Split is unconfirmed [U] |
| Own PA licence | Not realistic | RBI Master Direction 15 Sep 2025: ₹15 crore net worth at application, ₹25 crore by year 3, escrow account, merchant KYC |

Open points:
- Under invoicing, sellers can under-log orders or not pay. Mitigation idea: the bot itself produces the order log (the seller does not type it), and the first invoice is due before the second drop.
- Platform fee attracts **18% GST** once registered. Sellers without GST cannot claim it back, so it is a real cost to them. Registration threshold for services about ₹20L [U].
- Not collecting sale money means no e-commerce TCS liability, per a tax-site summary of CBIC Circular 194/06/2023 [U, secondary source].
- **Middle route to check:** Razorpay (or another gateway) partner/referral revenue share, where the seller opens their own account and we earn a share [U, not researched].
- Reported 0.4% UPI merchant fee above ₹2,000 (cap ₹300) from 15 Oct 2026; P2PM sellers under ₹1L/month exempt [U, press only, official release not opened].
- Razorpay's published pricing page showed odd numbers (2% "platform fee" on UPI, "Zero MDR") [U]. Check directly before quoting.
- Precedent for per-order cuts: Dukaan's free plan takes 4.99% per order, capped at ₹200.

## 2. Competitors (INR/month unless stated)

| Tool | Price | What it does for a Reels seller | Gap vs our idea |
|---|---|---|---|
| ManyChat | $29-39 (~₹2,500-3,400), sources conflict [U] | Instagram comment-to-DM | No UPI, COD or orders |
| Interakt | Instagram-only ₹999; Growth ₹2,799; Advanced ₹3,799; AI agent add-on ₹2,499-3,000 | WhatsApp + Instagram inbox, catalogue, checkout bot | Shopify-centric; markup on Meta rates (marketing ₹0.95-0.97, utility ₹0.14-0.16) |
| AiSensy | Free; ₹1,500; ₹3,200 | WhatsApp campaigns, bots | BSP markup (marketing ₹1.09, utility/service ₹0.145); not seller-order-focused |
| Wati | ₹2,499-2,999 [U] | WhatsApp team inbox | Priced above target |
| Zoko | about $49.99 [U] | Shopify WhatsApp commerce | Shopify-centric |
| Dukaan | Free (4.99% per order, cap ₹200); paid ₹2,500-50,000/yr | Storefront builder | Needs a store, not a chat flow |
| Bikayi | Status unconfirmed [U] | Storefront | n/a |
| ReplyKaro / Topmate Auto DM / SuperProfile | about ₹99 / ₹399 / ₹499 [U, vendor pages] | Instagram comment-to-DM only | No WhatsApp order flow or payments |

**Gap (researcher's inference, needs customer check):** the full chain below ₹1,000 for non-Shopify sellers. Risks: the cheap DM tools could add order flows, and Meta's own agent.

## 3. WhatsApp

- Cloud API can be used directly by a solo founder. To onboard many sellers you must become a **Tech Provider**: business verification, app review, demo videos. Whether a sole proprietor can pass verification is unconfirmed [U].
- **Unverified accounts** are limited to 250 unique users per 24h outside the service window. Replies inside the 24h window don't count, so an inbound wa.me flow works without verification.
- **India rates before 18% GST** (Meta direct): marketing ₹0.8631, utility ₹0.115, service ₹0.115 after the first 1,000 free per number per month (change from 1 Oct 2026). No India authentication rate found. The rate card changes again 1 Jan 2027, and INR billing becomes mandatory from 31 Dec 2026. All numbers here may move.
- Click-to-WhatsApp ads get a 7-day free window; plain wa.me links do not.
- **In-chat UPI:** Meta's India Payments API supports UPI intent with Razorpay. Its eligibility for tiny sellers was not checked [U].
- **AI policy:** general-purpose chatbots barred from 15 Jan 2026; business-specific order bots allowed [U, Oct 2025 source]. Our bot must stay order-focused.
- **Plain WhatsApp Business app:** 1 phone + 4 linked devices; broadcast lists of 256 reach only people who saved your number. No official hook for an AI agent. Catalogue limits and wa.me terms not confirmed [U]. This confirms the concierge test is feasible with a linked device, but it does not scale.

## 4. Instagram

- Private replies (comment-to-DM) are allowed for third parties: one DM per comment, within 7 days; follow-ups only after the user replies and within 24h (human_agent tag can extend to 7 days with its own review).
- Apps serving other businesses need app review for `instagram_manage_messages` and `business_management`, with a screencast; automation must respond within 30 seconds. Several solo tools are approved, but solo-founder approval odds are unknown [U].

## 5. Does ₹499 + % pencil out?

Assumptions: 100 orders/month, average order ₹600, 1% cut, one number per seller. Revenue ₹499 + ₹600 = about **₹1,099/seller/month** (if the cut is collected via invoicing, expect leakage).

| Case | Meta cost incl. GST | Notes |
|---|---|---|
| Low: 2 chats per order, 5 bot messages each, 200 utility templates | about ₹27 | Mostly inside the 1,000 free service messages |
| High: 4 chats per order, 8 messages each, 200 utility templates, 300 reminders sent as utility | about ₹370 | Reminders sent as marketing templates push it to about ₹630 |

LLM cost is not included. If a 1% cut leaks or sellers log few orders, revenue is closer to ₹499 and the high case eats most of it.

**Implication:** keep reminders as utility templates, cap bot turns per chat, and consider passing Meta fees through at cost above a message allowance.

## Not researched / skipped

GST rules on the platform fee (beyond the above), LLM token costs, Meta Verified price, PhonePe/Google Pay business and PayU/Juspay fees, live checks of ManyChat, Zoko, Bikayi pages, whether individual no-GST sellers can be onboarded to split products.

## Impact on the brainstorm (proposed edits, not yet applied)

- Pricing row: "₹499/month + small % per order" becomes "₹499/month + % billed monthly from the bot's order log (no payment routing)".
- Risk 1 (per-order cut) is resolved: invoicing only until turnover or a partner route changes it.
- Add the Meta-builds-it-itself risk, and the cheap Instagram-only DM tools as the real price anchor (₹99-499).

## Questions for you

<!-- QUESTION: Is a % cut worth the leakage and invoicing effort at all, or should the first 10 creators pay a flat ₹499 and we add the % later? -->
<!-- QUESTION: Are you happy for the concierge test to run on the creator's own WhatsApp Business app with you as a linked device, even though the app has no official hook for an AI agent? -->
