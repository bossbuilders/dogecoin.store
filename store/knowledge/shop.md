# Shopping on Dogecoin.Store

## Paying for an order {#pay}
source: store/templates/pages/dogecoin-payments.html
also: checkout, purchase, buy, how to pay, QR code, exact amount, matching code, weird number, decimals
Every order is paid in Dogecoin, from your own wallet straight to the seller's wallet. Checkout gives you a QR code, an address and an exact amount. Send that exact amount in one transaction, from ÐWallet, OG Wallet or any Dogecoin wallet. The amount includes a tiny matching code, under 0.001 DOGE, so your payment can be told apart from everyone else's.

## How long you have to pay {#pay-window}
source: store/templates/pages/dogecoin-payments.html
also: payment window, time limit, expired, too late, paid late, timer ran out
You have {payment_window_minutes} minutes to pay. Prices and stock are held until then. If you paid after the window closed, the payment isn't lost: it's still watched and a person reviews it. If you didn't pay, place the order again.

## When an order counts as paid {#confirmations}
source: store/templates/pages/dogecoin-payments.html
also: confirmation, confirmed, pending, still waiting, sent but not confirmed
An order is marked paid once its payment has {required_confirmations} confirmations on the Dogecoin blockchain. Dogecoin targets about one block a minute, so this usually takes several minutes. The payment page updates on its own.

## Sending the wrong amount {#wrong-amount}
source: store/templates/pages/support.html
also: sent too much, too little, overpaid, underpaid, mistake
Don't send again. Contact support with your order number and transaction ID, and we'll match the payment by hand.

## Costs shown at checkout {#checkout-costs}
source: store/templates/pages/dogecoin-payments.html
also: fees, ecosystem fee, price, tax, extra charge, network fee, exchange rate
Checkout lists every cost on its own line: products, shipping, tax if it applies, and the store's ecosystem fee. If a price is in Canadian or US dollars, checkout shows the exchange rate used and where it came from. Your wallet adds the Dogecoin network fee, which goes to the network and not to the store.

## Other ways to pay {#only-doge}
source: store/templates/pages/dogecoin-payments.html
also: credit card, PayPal, Visa, bitcoin, tokens, cash
The store takes Dogecoin only. It doesn't take cards, PayPal, other coins, or DRC-20 and Dunes tokens.

## Buying without an account {#guest}
source: store/templates/checkout.html
also: guest, sign up, register, email, login
You can check out as a guest with an email address for your receipt and tracking. If you sign in with your wallet, you don't need an email, and the order appears in your account.

## Tracking an order {#track}
source: store/templates/pages/support.html
also: where is my order, delivery, parcel, shipped, status
Your order page shows its status, payment, tracking and refunds. Open it from the link in your confirmation or use Track an order. Tracking appears once your parcel ships. Anyone with the link can see the order, so don't share it.

## Shipping {#shipping}
source: store/templates/pages/shipping-returns.html
also: delivery cost, how long does delivery take, country, abroad, international, ship to
Enter your country at checkout to see the shipping options and prices. If none appear, we don't ship there yet. Products from other sellers ship from the seller, at the seller's own rates. We don't promise delivery dates; tracking appears when the parcel ships.

## Returns and refunds {#refunds}
source: store/templates/pages/shipping-returns.html
also: refund, return, damaged, broken, faulty, hole, torn, wrong size, wrong item, money back
If something arrives damaged or isn't what you ordered, request a refund from your order page and say what happened. Approved refunds are sent in DOGE to a Dogecoin address you give, for the DOGE amount on your order. Custom-designed products are made to order and can only be refunded if they arrive faulty.

## Scams and private keys {#never-share-keys}
source: store/templates/pages/support.html
also: recovery phrase, seed phrase, WIF, password, scam, support asked, phishing, key
Dogecoin.Store never asks for your private key, recovery phrase, WIF or passphrase, by email, chat or anywhere on the site. Anyone who asks is not us. Don't give it to them.

## Selling on Dogecoin.Store {#sell}
source: store/templates/sell/home.html
also: seller, open a shop, become a seller, merchant, vendor, list my product
Sign in with OG Wallet and apply on the Sell page. You sign the application, and that wallet is where customers pay you. We review it. Then you set your shipping prices and taxes and add your products. Each new product is reviewed once before it goes live. You ship your own orders, and the store never holds your Dogecoin.

## Advertising {#ads}
source: store/templates/ads/index.html
also: ad, sponsor, banner, promote my business
You can book an ad space by the week on the Advertise page. Sign the booking with OG Wallet and pay in Dogecoin. Every ad is reviewed before it goes up and is labelled Sponsored. You can send a new image whenever you like.

## Tip jar {#tips}
source: store/templates/tip/jar.html
also: tip, donate, support the store
You can tip the store from any Dogecoin wallet. Tips go straight to the store's address and show on the public tip wall. Pick an amount to add your name and a note, or just send any amount to stay anonymous.

## Splitting sales with a ÐTag {#dtag}
source: docs/DTAG.md
also: dtag, split, stakeholders, share revenue, commission
A ÐTag is a Dogecoin QR code for one product or service, with a signed agreement on who gets what share. Customers pay its address. A split applies only after everyone in it has accepted. Everything can be checked on the blockchain.
