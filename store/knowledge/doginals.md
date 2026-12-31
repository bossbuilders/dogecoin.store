# Doginals

## What a Doginal is {#doginal-what}
source: store/templates/wallet/app.html
also: dogecoin asset, NFT, inscription, ordinals, inscribe meaning
A Doginal, also called a Dogecoin asset, is a file written onto Dogecoin itself, such as an image or text. It's public and permanent: nobody can edit or delete it.

## Making a Doginal {#inscribe}
source: docs/WALLET.md
also: inscribe, mint, create nft, upload image, cost, price, file size, how big, picture
when: wallet_enabled | Making Doginals in ÐWallet isn't open to everyone yet.
In ÐWallet, choose Inscribe a Dogecoin asset and pick a file up to 500 KB. It costs one price, network fee included: {inscribe_30_doge} DOGE up to 30 KB, {inscribe_100_doge} up to 100 KB, {inscribe_250_doge} up to 250 KB and {inscribe_500_doge} up to 500 KB. You see the price and the time before you confirm. It's permanent and public, so only publish what's yours. One file up to 5 MB can also be sent in parts, for the network fee plus {fee_inscribe_doge} DOGE a part. Files over about 30 KB are sent a part at a time, so keep the tab open until it finishes.

## Keeping Doginals from being spent {#doginal-protect}
source: docs/WALLET.md
also: spend by accident, protect, safe mode, coins kept aside, locked coins, missing balance
ÐWallet checks every coin and never pays with one that holds a Doginal. If the check is offline, it keeps coins under 1 DOGE aside until it's back, so part of your balance may be unavailable for a while.

## Buying a Doginal {#market-buy}
source: docs/WALLET.md
also: marketplace, buy nft, marketplace fee
when: market_enabled | The Doginals marketplace isn't open yet.
Buy it in ÐWallet from the marketplace. It goes straight from the seller's wallet to your vault, and the store never holds it. You pay the seller's price plus a marketplace fee of {market_fee}%, with a minimum of 0.01 DOGE.

## Selling a Doginal {#market-sell}
source: docs/WALLET.md
also: list, sell nft, fixed price, cancel listing, remove listing
when: market_enabled | The Doginals marketplace isn't open yet.
List it from the Doginals tab in ÐWallet at a fixed price, at a falling price, or as an auction. It stays in your wallet until someone pays. Hiding a listing only takes it off the marketplace. To make an old listing unusable for sure, move the Doginal, for example to your vault.

## Auctions and bids {#auction}
source: docs/WALLET.md
also: bid, how much higher, outbid, highest bidder, withdraw or take back a bid
when: market_enabled | The Doginals marketplace isn't open yet.
Each new bid must beat the top one by 5%, and by at least 0.01 DOGE. A bid in the last 5 minutes adds 5 minutes. The seller accepts a bid by signing it. You can withdraw a bid, and spending its coins makes sure it can't be used.

## Trading with someone {#trade}
source: docs/WALLET.md
also: swap with a friend, trade room, exchange nft
when: market_enabled | Trading Doginals isn't open yet.
Open a trade room in ÐWallet with the other person's address and share the link. Each of you picks what to give. Nothing moves until you've both signed the same single transaction, and each side pays half the network fee.

## DRC-20 and Dunes tokens {#tokens}
source: docs/WALLET.md
also: drc20, dunes, token balance, memecoin
when: tokens_enabled | ÐWallet doesn't show or send DRC-20 or Dunes tokens yet. It does protect coins that hold them from being spent by accident.
ÐWallet shows and sends DRC-20 and Dunes. Sending DRC-20 takes two steps. Tokens can't be called back, so check that the other side's wallet supports them. You can't use tokens to pay in the shop.

## Drops {#drops}
source: store/templates/drops/index.html
also: mint, launch collection, new collection, release
Drops are new Doginals from creators and from us, on the Drops page. You buy or bid in ÐWallet, and each one goes straight from the creator's wallet to yours. Creators make drops from the Drops tab in ÐWallet.

## Designing a collection {#studio}
source: store/templates/studio/index.html
also: studio, pixel art, generate, traits, rarity, create collection
In the Studio you draw pixel-art layers such as fur, eyes and hats, set how rare each one is, and generate unique pieces. Then you inscribe them in ÐWallet and drop them. Smaller pictures cost less to inscribe; 32 by 32 is a good size.
