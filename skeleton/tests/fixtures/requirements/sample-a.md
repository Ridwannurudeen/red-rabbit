# Requirements: cart-pricing

## Overview

A small Python package named `cart` (Python 3.12, standard library only) that prices a shopping cart. All monetary values use `decimal.Decimal`. No third-party runtime dependencies are permitted.

## Acceptance Criteria

1. **Line total calculation**
   WHEN a line item is created with a unit price and a quantity, the system SHALL compute the line total as the exact product of unit price and quantity; AND WHEN the quantity is negative, the system SHALL raise a `ValueError`.

2. **Cart subtotal**
   WHEN one or more line items are added to a cart, the system SHALL compute the cart subtotal as the sum of all line totals; AND WHEN the cart contains no line items, the system SHALL return a subtotal of `Decimal("0.00")`.

3. **Percentage discount cap**
   WHEN a percentage discount rate is applied to a cart, the system SHALL cap the effective rate at `50` percent so that no percentage discount can reduce the subtotal by more than half; AND WHEN the supplied rate exceeds `50`, the system SHALL silently clamp it to `50`.

4. **Fixed-amount coupon sequencing**
   WHEN both a percentage discount and a fixed-amount coupon are applied, the system SHALL apply the percentage discount to the subtotal first and then subtract the fixed coupon amount from the discounted result.

5. **Non-negative final total**
   WHEN discounts and coupons are applied and the computed result would be less than `Decimal("0.00")`, the system SHALL return `Decimal("0.00")` as the final total.

6. **Rounding**
   WHEN any monetary amount is returned by the package (line total, subtotal, or final total), the system SHALL round the value to exactly two decimal places using the `ROUND_HALF_UP` rounding mode.
