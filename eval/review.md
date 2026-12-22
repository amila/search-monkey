# Eval question review

Tick each box once you have checked the answer against the pages. Page numbers are positions in the PDF.

## 1. Drafted by Claude, added to questions.jsonl (14)

### [ ] x01
**Q:** Which had more net property, plant and equipment at year end FY2018, 3M or Boeing, and what were the two amounts?

**Expected:** Boeing: about $12.6 billion, against about $8.7 billion for 3M.

**Pages:** [3M_2018_10K.pdf p.58](../pdfs/3M_2018_10K.pdf#page=58), [BOEING_2018_10K.pdf p.52](../pdfs/BOEING_2018_10K.pdf#page=52)

*Combines financebench_id_04672 ($8.70) and financebench_id_10285 ($12645.00)*

### [ ] x02
**Q:** How much more did PepsiCo spend on capital expenditure in FY2021 than 3M did in FY2018?

**Expected:** About $3.0 billion (PepsiCo $4.60 billion, 3M $1,577 million).

**Pages:** [PEPSICO_2021_10K.pdf p.63](../pdfs/PEPSICO_2021_10K.pdf#page=63), [3M_2018_10K.pdf p.60](../pdfs/3M_2018_10K.pdf#page=60)

*Combines financebench_id_04980 ($4.60) and financebench_id_03029 ($1577.00)*

### [ ] x03
**Q:** Which had the higher inventory turnover (COGS / average inventory): Nike in FY2021 or Kraft Heinz in FY2019?

**Expected:** Kraft Heinz: 6.25, against 3.46 for Nike.

**Pages:** [NIKE_2021_10K.pdf p.59](../pdfs/NIKE_2021_10K.pdf#page=59), [NIKE_2021_10K.pdf p.61](../pdfs/NIKE_2021_10K.pdf#page=61), [KRAFTHEINZ_2019_10K.pdf p.50](../pdfs/KRAFTHEINZ_2019_10K.pdf#page=50), [KRAFTHEINZ_2019_10K.pdf p.52](../pdfs/KRAFTHEINZ_2019_10K.pdf#page=52)

*Combines financebench_id_04080 (3.46) and financebench_id_10499 (6.25)*

### [ ] x04
**Q:** Compare the working capital ratio (current assets / current liabilities) of Block at FY2016 with General Mills at FY2020. Which was higher?

**Expected:** Block: 1.73, against 0.68 for General Mills.

**Pages:** [BLOCK_2016_10K.pdf p.68](../pdfs/BLOCK_2016_10K.pdf#page=68), [GENERALMILLS_2020_10K.pdf p.50](../pdfs/GENERALMILLS_2020_10K.pdf#page=50)

*Combines financebench_id_04660 (1.73) and financebench_id_03471 (0.68)*

### [ ] x05
**Q:** Was days payable outstanding higher for Amazon in FY2017 or for Walmart in FY2018? DPO = 365 * average accounts payable / (COGS + change in inventory).

**Expected:** Amazon: 93.86 days, against 42.69 days for Walmart.

**Pages:** [AMAZON_2017_10K.pdf p.38](../pdfs/AMAZON_2017_10K.pdf#page=38), [AMAZON_2017_10K.pdf p.40](../pdfs/AMAZON_2017_10K.pdf#page=40), [WALMART_2018_10K.pdf p.57](../pdfs/WALMART_2018_10K.pdf#page=57), [WALMART_2018_10K.pdf p.59](../pdfs/WALMART_2018_10K.pdf#page=59)

*Combines financebench_id_06655 (93.86) and financebench_id_06247 (42.69)*

### [ ] x06
**Q:** How did Adobe's operating cash flow ratio (cash from operations / total current liabilities) change between FY2015 and FY2017?

**Expected:** It rose from 0.66 to 0.83.

**Pages:** [ADOBE_2015_10K.pdf p.59](../pdfs/ADOBE_2015_10K.pdf#page=59), [ADOBE_2015_10K.pdf p.63](../pdfs/ADOBE_2015_10K.pdf#page=63), [ADOBE_2017_10K.pdf p.57](../pdfs/ADOBE_2017_10K.pdf#page=57), [ADOBE_2017_10K.pdf p.61](../pdfs/ADOBE_2017_10K.pdf#page=61)

*Combines financebench_id_04735 (0.66) and financebench_id_03856 (0.83)*

### [ ] n01
**Q:** What was Tesla's total revenue in FY2022?

**Expected:** Not found in the documents.

**Pages:** none

*No Tesla filing; 'Tesla' appears in none of the PDFs.*

### [ ] n02
**Q:** What were Apple's iPhone net sales in FY2021?

**Expected:** Not found in the documents.

**Pages:** none

*No Apple filing; other filings mention the iPhone only in passing.*

### [ ] n03
**Q:** What was 3M's capital expenditure in FY2025?

**Expected:** Not found in the documents.

**Pages:** none

*Latest 3M filing is the 2023 Q2 10-Q.*

### [ ] n04
**Q:** What were Costco's total net sales in FY2024?

**Expected:** Not found in the documents.

**Pages:** none

*Only the FY2021 10-K is in the set.*

### [ ] n05
**Q:** How many paid memberships did Netflix have at the end of FY2023?

**Expected:** Not found in the documents.

**Pages:** none

*Latest Netflix filing is FY2017.*

### [ ] n06
**Q:** What was Amazon's AWS net sales figure for Q3 2023?

**Expected:** Not found in the documents.

**Pages:** none

*Only Amazon's FY2017 and FY2019 10-Ks are in the set.*

### [ ] n07
**Q:** What was Pfizer's total revenue for the full year 2023?

**Expected:** Not found in the documents.

**Pages:** none

*Near miss: there is a 2023 Q2 10-Q but no full-year 2023 filing.*

### [ ] n08
**Q:** What total compensation did Boeing's chief executive receive in FY2022?

**Expected:** Not found in the documents.

**Pages:** none

*10-K takes executive pay from the proxy statement; no pay table in either Boeing filing.*

## 2. FinanceBench, lower page match (9)

### [ ] financebench_id_02608
**Q:** In agreement with the information outlined in the income statement, what is the FY2015 - FY2017 3 year average net profit margin (as a %) for Best Buy? Answer in units of percents and round to one decimal place.

**Expected:** 2.8%

**Pages:** [BESTBUY_2017_10K.pdf p.56](../pdfs/BESTBUY_2017_10K.pdf#page=56)

*Check: p.56: 78% of the evidence words found*

### [ ] financebench_id_04417
**Q:** What is the year end FY2019 total amount of inventories for Best Buy? Answer in USD millions. Base your judgments on the information provided primarily in the balance sheet.

**Expected:** $5409.00

**Pages:** [BESTBUY_2019_10K.pdf p.52](../pdfs/BESTBUY_2019_10K.pdf#page=52)

*Check: p.52: 76% of the evidence words found*

### [ ] financebench_id_04660
**Q:** Considering the data in the balance sheet, what is Block's (formerly known as Square) FY2016 working capital ratio? Define working capital ratio as total current assets divided by total current liabilities. Round your answer to two decimal places.

**Expected:** 1.73

**Pages:** [BLOCK_2016_10K.pdf p.68](../pdfs/BLOCK_2016_10K.pdf#page=68)

*Check: p.68: 66% of the evidence words found*

### [ ] financebench_id_03838
**Q:** What is the FY2019 - FY2020 total revenue growth rate for Block (formerly known as Square)? Answer in units of percents and round to one decimal place. Approach the question asked by assuming the standpoint of an investment banking analyst who only has access to the statement of income.

**Expected:** 101.5%

**Pages:** [BLOCK_2020_10K.pdf p.86](../pdfs/BLOCK_2020_10K.pdf#page=86)

*Check: p.86: 79% of the evidence words found*

### [ ] financebench_id_07661
**Q:** Using the cash flow statement, answer the following question to the best of your abilities: how much did Block (formerly known as Square) generate in cash flow from operating activities in FY2020? Answer in USD millions.

**Expected:** $382.00

**Pages:** [BLOCK_2020_10K.pdf p.90](../pdfs/BLOCK_2020_10K.pdf#page=90)

*Check: p.90: 72% of the evidence words found*

### [ ] financebench_id_10130
**Q:** Based on the information provided primarily in the balance sheet and the statement of income, what is FY2020 days payable outstanding (DPO) for Corning? DPO is defined as: 365 * (average accounts payable between FY2019 and FY2020) / (FY2020 COGS + change in inventory between FY2019 and FY2020). Round your answer to two decimal places.

**Expected:** 63.86

**Pages:** [CORNING_2020_10K.pdf p.70](../pdfs/CORNING_2020_10K.pdf#page=70), [CORNING_2020_10K.pdf p.72](../pdfs/CORNING_2020_10K.pdf#page=72)

*Check: p.70: 76% of the evidence words found; p.72: 70% of the evidence words found*

### [ ] financebench_id_02981
**Q:** Taking into account the information outlined in the income statement, what is the FY2019 - FY2021 3 year average unadjusted operating income % margin for Corning? Answer in units of percents and round to one decimal place.

**Expected:** 10.3%

**Pages:** [CORNING_2021_10K.pdf p.65](../pdfs/CORNING_2021_10K.pdf#page=65)

*Check: p.65: 73% of the evidence words found*

### [ ] financebench_id_05915
**Q:** What is the FY2018 fixed asset turnover ratio for CVS Health? Fixed asset turnover ratio is defined as: FY2018 revenue / (average PP&E between FY2017 and FY2018). Round your answer to two decimal places. Calculate what was asked by utilizing the line items clearly shown in the P&L statement and the balance sheet.

**Expected:** 17.98

**Pages:** [CVSHEALTH_2018_10K.pdf p.302](../pdfs/CVSHEALTH_2018_10K.pdf#page=302), [CVSHEALTH_2018_10K.pdf p.304](../pdfs/CVSHEALTH_2018_10K.pdf#page=304)

*Check: p.302: 74% of the evidence words found; p.304: 66% of the evidence words found*

### [ ] financebench_id_03849
**Q:** What is the FY2018 - FY2020 3 year average of capex as a % of revenue for MGM Resorts? Answer in units of percents and round to one decimal place. Please utilize information provided primarily within the statement of cash flows and the statement of income.

**Expected:** 7.9%

**Pages:** [MGMRESORTS_2020_10K.pdf p.65](../pdfs/MGMRESORTS_2020_10K.pdf#page=65), [MGMRESORTS_2020_10K.pdf p.67](../pdfs/MGMRESORTS_2020_10K.pdf#page=67)

*Check: p.67: 75% of the evidence words found*

## 3. FinanceBench, the rest (141)

### [ ] financebench_id_03029
**Q:** What is the FY2018 capital expenditure amount (in USD millions) for 3M? Give a response to the question by relying on the details shown in the cash flow statement.

**Expected:** $1577.00

**Pages:** [3M_2018_10K.pdf p.60](../pdfs/3M_2018_10K.pdf#page=60)

### [ ] financebench_id_04672
**Q:** Assume that you are a public equities analyst. Answer the following question by primarily using information that is shown in the balance sheet: what is the year end FY2018 net PPNE for 3M? Answer in USD billions.

**Expected:** $8.70

**Pages:** [3M_2018_10K.pdf p.58](../pdfs/3M_2018_10K.pdf#page=58)

### [ ] financebench_id_00499
**Q:** Is 3M a capital-intensive business based on FY2022 data?

**Expected:** No, the company is managing its CAPEX and Fixed Assets pretty efficiently, which is evident from below key metrics:
CAPEX/Revenue Ratio: 5.1%
Fixed assets/Total Assets: 20%
Return on Assets= 12.4%

**Pages:** [3M_2022_10K.pdf p.48](../pdfs/3M_2022_10K.pdf#page=48), [3M_2022_10K.pdf p.50](../pdfs/3M_2022_10K.pdf#page=50), [3M_2022_10K.pdf p.52](../pdfs/3M_2022_10K.pdf#page=52)

### [ ] financebench_id_01226
**Q:** What drove operating margin change as of FY2022 for 3M? If operating margin is not a useful metric for a company like this, then please state that and explain why.

**Expected:** Operating Margin for 3M in FY2022 has decreased by 1.7% primarily due to: 
-Decrease in gross Margin
-mostly one-off charges including Combat Arms Earplugs litigation, impairment related to exiting PFAS manufacturing, costs related to exiting Russia and divestiture-related restructuring
charges

**Pages:** [3M_2022_10K.pdf p.27](../pdfs/3M_2022_10K.pdf#page=27)

### [ ] financebench_id_01865
**Q:** If we exclude the impact of M&A, which segment has dragged down 3M's overall growth in 2022?

**Expected:** The consumer segment shrunk by 0.9% organically.

**Pages:** [3M_2022_10K.pdf p.25](../pdfs/3M_2022_10K.pdf#page=25)

### [ ] financebench_id_00807
**Q:** Does 3M have a reasonably healthy liquidity profile based on its quick ratio for Q2 of FY2023? If the quick ratio is not relevant to measure liquidity, please state that and explain why.

**Expected:** No. The quick ratio for 3M was 0.96 by Jun'23 close, which needs a bit of an improvement to touch the 1x mark

**Pages:** [3M_2023Q2_10Q.pdf p.5](../pdfs/3M_2023Q2_10Q.pdf#page=5)

### [ ] financebench_id_00941
**Q:** Which debt securities are registered to trade on a national securities exchange under 3M's name as of Q2 of 2023?

**Expected:** Following debt securities registered under 3M's name are listed to trade on the New York Stock Exchange:
-1.500% Notes due 2026 (Trading Symbol: MMM26)
-1.750% Notes due 2030 (Trading Symbol: MMM30)
-1.500% Notes due 2031 (Trading Symbol: MMM31)

**Pages:** [3M_2023Q2_10Q.pdf p.1](../pdfs/3M_2023Q2_10Q.pdf#page=1)

### [ ] financebench_id_01858
**Q:** Does 3M maintain a stable trend of dividend distribution?

**Expected:** Yes, not only they distribute the dividends on a routine basis, 3M has also been increasing the per share dividend for consecutive 65 years

**Pages:** [3M_2023Q2_10Q.pdf p.62](../pdfs/3M_2023Q2_10Q.pdf#page=62)

### [ ] financebench_id_02987
**Q:** What is the FY2019 fixed asset turnover ratio for Activision Blizzard? Fixed asset turnover ratio is defined as: FY2019 revenue / (average PP&E between FY2018 and FY2019). Round your answer to two decimal places. Base your judgments on the information provided primarily in the statement of income and the statement of financial position.

**Expected:** 24.26

**Pages:** [ACTIVISIONBLIZZARD_2019_10K.pdf p.69](../pdfs/ACTIVISIONBLIZZARD_2019_10K.pdf#page=69), [ACTIVISIONBLIZZARD_2019_10K.pdf p.70](../pdfs/ACTIVISIONBLIZZARD_2019_10K.pdf#page=70)

### [ ] financebench_id_07966
**Q:** What is the FY2017 - FY2019 3 year average of capex as a % of revenue for Activision Blizzard? Answer in units of percents and round to one decimal place. Calculate (or extract) the answer from the statement of income and the cash flow statement.

**Expected:** 1.9%

**Pages:** [ACTIVISIONBLIZZARD_2019_10K.pdf p.70](../pdfs/ACTIVISIONBLIZZARD_2019_10K.pdf#page=70), [ACTIVISIONBLIZZARD_2019_10K.pdf p.73](../pdfs/ACTIVISIONBLIZZARD_2019_10K.pdf#page=73)

### [ ] financebench_id_04735
**Q:** You are an investment banker and your only resource(s) to answer the following question is (are): the statement of financial position and the cash flow statement. Here's the question: what is the FY2015 operating cash flow ratio for Adobe? Operating cash flow ratio is defined as: cash from operations / total current liabilities. Round your answer to two decimal places.

**Expected:** 0.66

**Pages:** [ADOBE_2015_10K.pdf p.59](../pdfs/ADOBE_2015_10K.pdf#page=59), [ADOBE_2015_10K.pdf p.63](../pdfs/ADOBE_2015_10K.pdf#page=63)

### [ ] financebench_id_07507
**Q:** What is Adobe's year-over-year change in unadjusted operating income from FY2015 to FY2016 (in units of percents and round to one decimal place)? Give a solution to the question by using the income statement.

**Expected:** 65.4%

**Pages:** [ADOBE_2016_10K.pdf p.62](../pdfs/ADOBE_2016_10K.pdf#page=62)

### [ ] financebench_id_03856
**Q:** What is the FY2017 operating cash flow ratio for Adobe? Operating cash flow ratio is defined as: cash from operations / total current liabilities. Round your answer to two decimal places. Please utilize information provided primarily within the balance sheet and the cash flow statement.

**Expected:** 0.83

**Pages:** [ADOBE_2017_10K.pdf p.57](../pdfs/ADOBE_2017_10K.pdf#page=57), [ADOBE_2017_10K.pdf p.61](../pdfs/ADOBE_2017_10K.pdf#page=61)

### [ ] financebench_id_00438
**Q:** Does Adobe have an improving operating margin profile as of FY2022? If operating margin is not a useful metric for a company like this, then state that and explain why.

**Expected:** No the operating margins of Adobe have recently declined from 36.8% in FY 2021 to 34.6% in FY2022. A drop by 2.2% in a year.

**Pages:** [ADOBE_2022_10K.pdf p.54](../pdfs/ADOBE_2022_10K.pdf#page=54)

### [ ] financebench_id_00591
**Q:** Does Adobe have an improving Free cashflow conversion as of FY2022?

**Expected:** Yes, the FCF conversion (using net income as the denominator) for Adobe has improved by ~13% from 143% in 2021 to 156% in 2022

**Pages:** [ADOBE_2022_10K.pdf p.57](../pdfs/ADOBE_2022_10K.pdf#page=57)

### [ ] financebench_id_01319
**Q:** What is the quantity of restructuring costs directly outlined in AES Corporation's income statements for FY2022? If restructuring costs are not explicitly outlined then state 0.

**Expected:** 0

**Pages:** [AES_2022_10K.pdf p.132](../pdfs/AES_2022_10K.pdf#page=132)

### [ ] financebench_id_00540
**Q:** Roughly how many times has AES Corporation sold its inventory in FY2022? Calculate inventory turnover ratio for the FY2022; if conventional inventory management is not meaningful for the company then state that and explain why.

**Expected:** AES has converted inventory 9.5 times in FY 2022.

**Pages:** [AES_2022_10K.pdf p.130](../pdfs/AES_2022_10K.pdf#page=130), [AES_2022_10K.pdf p.132](../pdfs/AES_2022_10K.pdf#page=132)

### [ ] financebench_id_10420
**Q:** Based on the information provided primarily in the statement of financial position and the statement of income, what is AES's FY2022 return on assets (ROA)? ROA is defined as: FY2022 net income / (average total assets between FY2021 and FY2022). Round your answer to two decimal places.

**Expected:** -0.02

**Pages:** [AES_2022_10K.pdf p.130](../pdfs/AES_2022_10K.pdf#page=130), [AES_2022_10K.pdf p.132](../pdfs/AES_2022_10K.pdf#page=132)

### [ ] financebench_id_06655
**Q:** What is Amazon's FY2017 days payable outstanding (DPO)? DPO is defined as: 365 * (average accounts payable between FY2016 and FY2017) / (FY2017 COGS + change in inventory between FY2016 and FY2017). Round your answer to two decimal places. Address the question by using the line items and information shown within the balance sheet and the P&L statement.

**Expected:** 93.86

**Pages:** [AMAZON_2017_10K.pdf p.38](../pdfs/AMAZON_2017_10K.pdf#page=38), [AMAZON_2017_10K.pdf p.40](../pdfs/AMAZON_2017_10K.pdf#page=40)

### [ ] financebench_id_08135
**Q:** What is Amazon's year-over-year change in revenue from FY2016 to FY2017 (in units of percents and round to one decimal place)? Calculate what was asked by utilizing the line items clearly shown in the statement of income.

**Expected:** 30.8%

**Pages:** [AMAZON_2017_10K.pdf p.38](../pdfs/AMAZON_2017_10K.pdf#page=38)

### [ ] financebench_id_08286
**Q:** By drawing conclusions from the information stated only in the income statement, what is Amazon's FY2019 net income attributable to shareholders (in USD millions)?

**Expected:** $11588.00

**Pages:** [AMAZON_2019_10K.pdf p.38](../pdfs/AMAZON_2019_10K.pdf#page=38)

### [ ] financebench_id_03882
**Q:** What is Amcor's year end FY2020 net AR (in USD millions)? Address the question by adopting the perspective of a financial analyst who can only use the details shown within the balance sheet.

**Expected:** $1616.00

**Pages:** [AMCOR_2020_10K.pdf p.50](../pdfs/AMCOR_2020_10K.pdf#page=50)

### [ ] financebench_id_01935
**Q:** What was the key agenda of the AMCOR's 8k filing dated 1st July 2022?

**Expected:** Amcor Finance (USA), Inc. and Amcor Flexibles North America, Inc., entered into supplemental indentures relating to Guaranteed Senior Notes due 2026 and 2028. This involved the substitution of the Substitute Issuer (Amcor Flexibles North America) for the Former Issuer (Amcor Finance) and the assumption of covenants under the indentures. (In essence a novation agreement)

**Pages:** [AMCOR_2022_8K_dated-2022-07-01.pdf p.2](../pdfs/AMCOR_2022_8K_dated-2022-07-01.pdf#page=2)

### [ ] financebench_id_00799
**Q:** Has AMCOR's quick ratio improved or declined between FY2023 and FY2022? If the quick ratio is not something that a financial analyst would ask about a company like this, then state that and explain why.

**Expected:** The quick ratio has slightly improved from 0.67 times to 0.69 times between FY 2023 and FY 2022.(3.4% jump)

**Pages:** [AMCOR_2023_10K.pdf p.52](../pdfs/AMCOR_2023_10K.pdf#page=52)

### [ ] financebench_id_01079
**Q:** What are major acquisitions that AMCOR has done in FY2023, FY2022 and FY2021?

**Expected:** Amcor completed these acquisitions during FY2023:
-100% equity interest of a flexibles manufacturing company in the Czech Republic
- 100% equity interest in a medical device packaging manufacturing site in
Shanghai, China.
-acquisition of a New Zealand-based leading manufacturer of state-of-the-art, automated protein
packaging machines.

**Pages:** [AMCOR_2023_10K.pdf p.64](../pdfs/AMCOR_2023_10K.pdf#page=64)

### [ ] financebench_id_01148
**Q:** What industry does AMCOR primarily operate in?

**Expected:** Amcor is a global leader in packaging production for various use cases.

**Pages:** [AMCOR_2023_10K.pdf p.5](../pdfs/AMCOR_2023_10K.pdf#page=5)

### [ ] financebench_id_00684
**Q:** Does AMCOR have an improving gross margin profile as of FY2023? If gross margin is not a useful metric for a company like this, then state that and explain why.

**Expected:** No. For AMCOR there has been a slight decline in gross margins by 0.8%.

**Pages:** [AMCOR_2023_10K.pdf p.50](../pdfs/AMCOR_2023_10K.pdf#page=50)

### [ ] financebench_id_01936
**Q:** What is the nature & purpose of AMCOR's restructuring liability as oF Q2 of FY2023 close?

**Expected:** 87% of the total restructuring liability is related Employee liabilities.

**Pages:** [AMCOR_2023Q2_10Q.pdf p.15](../pdfs/AMCOR_2023Q2_10Q.pdf#page=15)

### [ ] financebench_id_01928
**Q:** What Was AMCOR's Adjusted Non GAAP EBITDA for FY 2023

**Expected:** AMCOR's Adj. EBITDA was $2,018mn in FY 2023

**Pages:** [AMCOR_2023Q4_EARNINGS.pdf p.12](../pdfs/AMCOR_2023Q4_EARNINGS.pdf#page=12)

### [ ] financebench_id_01930
**Q:** How much was the Real change in Sales for AMCOR in FY 2023 vs FY 2022, if we exclude the impact of FX movement, passthrough costs and one-off items?

**Expected:** The Real Growth was flat in FY 2023 vs FY 2022.

**Pages:** [AMCOR_2023Q4_EARNINGS.pdf p.10](../pdfs/AMCOR_2023Q4_EARNINGS.pdf#page=10)

### [ ] financebench_id_03069
**Q:** Answer the following question as if you are an equity research analyst and have lost internet connection so you do not have access to financial metric providers. According to the details clearly outlined within the P&L statement and the statement of cash flows, what is the FY2015 depreciation and amortization (D&A from cash flow statement) % margin for AMD?

**Expected:** 4.2%

**Pages:** [AMD_2015_10K.pdf p.56](../pdfs/AMD_2015_10K.pdf#page=56), [AMD_2015_10K.pdf p.60](../pdfs/AMD_2015_10K.pdf#page=60)

### [ ] financebench_id_00222
**Q:** Does AMD have a reasonably healthy liquidity profile based on its quick ratio for FY22? If the quick ratio is not relevant to measure liquidity, please state that and explain why.

**Expected:** Yes. The quick ratio is 1.57, calculated as (cash and cash equivalents+Short term investments+Accounts receivable, net+receivables from related parties)/ (current liabilities).

**Pages:** [AMD_2022_10K.pdf p.56](../pdfs/AMD_2022_10K.pdf#page=56)

### [ ] financebench_id_00995
**Q:** What are the major products and services that AMD sells as of FY22?

**Expected:** AMD sells server microprocessors (CPUs) and graphics processing units (GPUs), data processing units (DPUs), Field Programmable Gate Arrays (FPGAs), and Adaptive System-on-Chip (SoC) products for data centers; CPUs, accelerated processing units (APUs) that integrate CPUs and GPUs, and chipsets for desktop and notebook personal computers; discrete GPUs, and semi-custom SoC products and development services; and embedded CPUs, GPUs, APUs, FPGAs, and Adaptive SoC products.

**Pages:** [AMD_2022_10K.pdf p.4](../pdfs/AMD_2022_10K.pdf#page=4)

### [ ] financebench_id_01198
**Q:** What drove revenue change as of the FY22 for AMD?

**Expected:** In 2022, AMD reported Higher sales of their EPYC server processors, higher semi-custom product sales, and the inclusion of Xilinx embedded product sales

**Pages:** [AMD_2022_10K.pdf p.43](../pdfs/AMD_2022_10K.pdf#page=43)

### [ ] financebench_id_00917
**Q:** What drove operating margin change as of the FY22 for AMD? If operating margin is not a useful metric for a company like this, then please state that and explain why.

**Expected:** The decrease in AMD's operating income was primarily driven by amortization of intangible assets associated with the Xilinx acquisition

**Pages:** [AMD_2022_10K.pdf p.43](../pdfs/AMD_2022_10K.pdf#page=43)

### [ ] financebench_id_01279
**Q:** Among operations, investing, and financing activities, which brought in the most (or lost the least) cash flow for AMD in FY22?

**Expected:** In 2022, AMD brought in the most cashflow from Operations

**Pages:** [AMD_2022_10K.pdf p.58](../pdfs/AMD_2022_10K.pdf#page=58)

### [ ] financebench_id_00563
**Q:** From FY21 to FY22, excluding Embedded, in which AMD reporting segment did sales proportionally increase the most?

**Expected:** Data Center

**Pages:** [AMD_2022_10K.pdf p.48](../pdfs/AMD_2022_10K.pdf#page=48)

### [ ] financebench_id_00757
**Q:** Did AMD report customer concentration in FY22?

**Expected:** Yes, one customer accounted for 16% of consolidated net revenue

**Pages:** [AMD_2022_10K.pdf p.12](../pdfs/AMD_2022_10K.pdf#page=12)

### [ ] financebench_id_00476
**Q:** Which debt securities are registered to trade on a national securities exchange under American Express' name as of 2022?

**Expected:** There are none

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.1](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=1)

### [ ] financebench_id_01028
**Q:** What are the geographies that American Express primarily operates in as of 2022?

**Expected:** United States, EMEA, APAC, and LACC

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.155](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=155)

### [ ] financebench_id_00723
**Q:** Does AMEX have an improving operating margin profile as of 2022? If operating margin is not a useful metric for a company like this, then state that and explain why.

**Expected:** Performance is not measured through operating margin

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.96](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=96)

### [ ] financebench_id_00720
**Q:** What drove gross margin change as of the FY2022 for American Express? If gross margin is not a useful metric for a company like this, then please state that and explain why.

**Expected:** Performance is not measured through gross margin

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.96](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=96)

### [ ] financebench_id_01351
**Q:** How much has the effective tax rate of American Express changed between FY2021 and FY2022?

**Expected:** The effective tax rate for American Express has changed/dropped from 24.6% in FY 2021 to 21.6% in FY 2022.

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.44](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=44)

### [ ] financebench_id_01964
**Q:** What was the largest liability in American Express's Balance Sheet in 2022?

**Expected:** Customer deposits

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.98](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=98)

### [ ] financebench_id_01981
**Q:** Was American Express able to retain card members during 2022?

**Expected:** Yes

**Pages:** [AMERICANEXPRESS_2022_10K.pdf p.45](../pdfs/AMERICANEXPRESS_2022_10K.pdf#page=45)

### [ ] financebench_id_05718
**Q:** How much (in USD billions) did American Water Works pay out in cash dividends for FY2020? Compute or extract the answer by primarily using the details outlined in the statement of cash flows.

**Expected:** $0.40

**Pages:** [AMERICANWATERWORKS_2020_10K.pdf p.86](../pdfs/AMERICANWATERWORKS_2020_10K.pdf#page=86)

### [ ] financebench_id_04254
**Q:** Basing your judgments off of the cash flow statement and the income statement, what is American Water Works's FY2021 unadjusted operating income + depreciation and amortization from the cash flow statement (unadjusted EBITDA) in USD millions?

**Expected:** $1832.00

**Pages:** [AMERICANWATERWORKS_2021_10K.pdf p.86](../pdfs/AMERICANWATERWORKS_2021_10K.pdf#page=86), [AMERICANWATERWORKS_2021_10K.pdf p.88](../pdfs/AMERICANWATERWORKS_2021_10K.pdf#page=88)

### [ ] financebench_id_00070
**Q:** Does American Water Works have positive working capital based on FY2022 data? If working capital is not a useful or relevant metric for this company, then please state that and explain why.

**Expected:** No, American Water Works had negative working capital of -$1561M in FY 2022.

**Pages:** [AMERICANWATERWORKS_2022_10K.pdf p.81](../pdfs/AMERICANWATERWORKS_2022_10K.pdf#page=81), [AMERICANWATERWORKS_2022_10K.pdf p.82](../pdfs/AMERICANWATERWORKS_2022_10K.pdf#page=82)

### [ ] financebench_id_00685
**Q:** Are Best Buy's gross margins historically consistent (not fluctuating more than roughly 2% each year)? If gross margins are not a relevant metric for a company like this, then please state that and explain why.

**Expected:** Yes, the margins have been consistent, there has been a minor decline of 1.1% in gross margins between FY2022 and FY2023.

**Pages:** [BESTBUY_2023_10K.pdf p.40](../pdfs/BESTBUY_2023_10K.pdf#page=40)

### [ ] financebench_id_01077
**Q:** What are major acquisitions that Best Buy has done in FY2023, FY2022 and FY2021?

**Expected:** Best Buy closed two acquisitions, both these companies were already partially owned by Best Buy, but Best Buy acquired all outstanding shares of these two companies during FY 2022: (1) Current Health Ltd and (2) Two Peaks, LLC d/b/a Yardbird Furniture

**Pages:** [BESTBUY_2023_10K.pdf p.51](../pdfs/BESTBUY_2023_10K.pdf#page=51)

### [ ] financebench_id_01275
**Q:** Among operations, investing, and financing activities, which brought in the most (or lost the least) cash flow for Best Buy in FY2023?

**Expected:** Best Buy generated the most cash flow from operating activities in FY 2023 ($1.8 bn)

**Pages:** [BESTBUY_2023_10K.pdf p.42](../pdfs/BESTBUY_2023_10K.pdf#page=42)

### [ ] financebench_id_00288
**Q:** Was there any drop in Cash & Cash equivalents between FY 2023 and Q2 of FY2024?

**Expected:** Yes, there was a decline of ~42% between FY2023 and Q2 of FY 2024.

**Pages:** [BESTBUY_2024Q2_10Q.pdf p.20](../pdfs/BESTBUY_2024Q2_10Q.pdf#page=20)

### [ ] financebench_id_00460
**Q:** Was there any change in the number of Best Buy stores between Q2 of FY2024 and FY2023?

**Expected:** Yes, there is decline in number stores by 1.32% from 982 stores in Q2 FY 2023 to 969 by the end of Q2 FY2024.

**Pages:** [BESTBUY_2024Q2_10Q.pdf p.17](../pdfs/BESTBUY_2024Q2_10Q.pdf#page=17)

### [ ] financebench_id_01902
**Q:** Which Best Buy product category performed the best (by top line) in the domestic (USA) Market during Q2 of FY2024?

**Expected:** The entertainment segment experienced the highest growth of 9% during Q2 FY2024, primarily from gaming division.

**Pages:** [BESTBUY_2024Q2_10Q.pdf p.18](../pdfs/BESTBUY_2024Q2_10Q.pdf#page=18)

### [ ] financebench_id_10285
**Q:** We need to calculate a financial metric by using information only provided within the balance sheet. Please answer the following question: what is Boeing's year end FY2018 net property, plant, and equipment (in USD millions)?

**Expected:** $12645.00

**Pages:** [BOEING_2018_10K.pdf p.52](../pdfs/BOEING_2018_10K.pdf#page=52)

### [ ] financebench_id_00517
**Q:** Are there any product categories / service categories that represent more than 20% of Boeing's revenue for FY2022?

**Expected:** Yes. Boeing has product and service categories that represent more than 20% of Boeing's revenue for FY2022. These categories are Commercial Airplanes which comprises 39% of total revenue, Defence which comprises 35% of total revenue and Services which comprises 26% of total revenue.

**Pages:** [BOEING_2022_10K.pdf p.62](../pdfs/BOEING_2022_10K.pdf#page=62)

### [ ] financebench_id_01091
**Q:** Has Boeing reported any materially important ongoing legal battles from FY2022?

**Expected:** Yes. Multiple lawsuits have been filed against Boeing resulting from a 2018 Lion Air crash and a 2019 Ethiopian Airlines crash.

**Pages:** [BOEING_2022_10K.pdf p.113](../pdfs/BOEING_2022_10K.pdf#page=113)

### [ ] financebench_id_00678
**Q:** Does Boeing have an improving gross margin profile as of FY2022? If gross margin is not a useful metric for a company like this, then state that and explain why.

**Expected:** Yes. Boeing has an improving gross margin profile as of FY2022. Gross profit improved from $3,017 million in FY2021 to $3,502 million in FY2022. Gross margin % improved from 4.8% in FY2021 to 5.3% in FY2022.

**Pages:** [BOEING_2022_10K.pdf p.55](../pdfs/BOEING_2022_10K.pdf#page=55)

### [ ] financebench_id_01290
**Q:** Who are the primary customers of Boeing as of FY2022?

**Expected:** Boeing's primary customers as of FY2022 are a limited number of commercial airlines and the US government. The US government accounted for 40% of Boeing's total revenues in FY2022.

**Pages:** [BOEING_2022_10K.pdf p.8](../pdfs/BOEING_2022_10K.pdf#page=8), [BOEING_2022_10K.pdf p.10](../pdfs/BOEING_2022_10K.pdf#page=10), [BOEING_2022_10K.pdf p.14](../pdfs/BOEING_2022_10K.pdf#page=14)

### [ ] financebench_id_00464
**Q:** Is Boeing's business subject to cyclicality?

**Expected:** Yes, Boeing's business is subject to cyclicality due to its exposure to the airline industry which is a cyclical industry.

**Pages:** [BOEING_2022_10K.pdf p.8](../pdfs/BOEING_2022_10K.pdf#page=8)

### [ ] financebench_id_00494
**Q:** What production rate changes is Boeing forecasting for FY2023?

**Expected:** Boeing forecasts an increase in the production rates for the 737, 777X and 787 aircrafts in 2023.

**Pages:** [BOEING_2022_10K.pdf p.9](../pdfs/BOEING_2022_10K.pdf#page=9)

### [ ] financebench_id_00585
**Q:** How does Boeing's effective tax rate in FY2022 compare to FY2021?

**Expected:** Effective tax rate in FY2022 was 0.62%, compared to  -14.76% in FY2021.

**Pages:** [BOEING_2022_10K.pdf p.55](../pdfs/BOEING_2022_10K.pdf#page=55)

### [ ] financebench_id_03473
**Q:** What is the FY2017 return on assets (ROA) for Coca Cola? ROA is defined as: FY2017 net income / (average total assets between FY2016 and FY2017). Round your answer to two decimal places. Give a response to the question by relying on the details shown in the balance sheet and the P&L statement.

**Expected:** 0.01

**Pages:** [COCACOLA_2017_10K.pdf p.74](../pdfs/COCACOLA_2017_10K.pdf#page=74), [COCACOLA_2017_10K.pdf p.76](../pdfs/COCACOLA_2017_10K.pdf#page=76)

### [ ] financebench_id_09724
**Q:** What is Coca Cola's FY2021 COGS % margin? Calculate what was asked by utilizing the line items clearly shown in the income statement.

**Expected:** 39.7%

**Pages:** [COCACOLA_2021_10K.pdf p.62](../pdfs/COCACOLA_2021_10K.pdf#page=62)

### [ ] financebench_id_06272
**Q:** What is Coca Cola's FY2022 dividend payout ratio (using total cash dividends paid and net income attributable to shareholders)? Round answer to two decimal places. Answer the question asked by assuming you only have access to information clearly displayed in the cash flow statement and the income statement.

**Expected:** 0.8

**Pages:** [COCACOLA_2022_10K.pdf p.63](../pdfs/COCACOLA_2022_10K.pdf#page=63), [COCACOLA_2022_10K.pdf p.66](../pdfs/COCACOLA_2022_10K.pdf#page=66)

### [ ] financebench_id_01346
**Q:** How much has the effective tax rate of Corning changed between FY2021 and FY2022?

**Expected:** The effective tax rate of Corning has changed from 20% in FY2021 to 23% in FY 2022.

**Pages:** [CORNING_2022_10K.pdf p.24](../pdfs/CORNING_2022_10K.pdf#page=24)

### [ ] financebench_id_00005
**Q:** Does Corning have positive working capital based on FY2022 data? If working capital is not a useful or relevant metric for this company, then please state that and explain why.

**Expected:** Yes. Corning had a positive working capital amount of $831 million by FY 2022 close. This answer considers only operating current assets and current liabilities that were clearly shown in the balance sheet.

**Pages:** [CORNING_2022_10K.pdf p.60](../pdfs/CORNING_2022_10K.pdf#page=60)

### [ ] financebench_id_04209
**Q:** Using only the information within the balance sheet, how much total assets did Costco have at the end of FY2021? Answer in USD millions.

**Expected:** $59268.00

**Pages:** [COSTCO_2021_10K.pdf p.38](../pdfs/COSTCO_2021_10K.pdf#page=38)

### [ ] financebench_id_00790
**Q:** Is CVS Health a capital-intensive business based on FY2022 data?

**Expected:** Yes, CVS Health requires an extensive asset base to operate, which is evident from its ROA of only 1.82% in 2022 and 3.39% in 2021, though it should be noted that a significant portion of this asset base is goodwill, and CVS's fixed assets/total assets ratio is on the lower side of 5.6%.

**Pages:** [CVSHEALTH_2022_10K.pdf p.108](../pdfs/CVSHEALTH_2022_10K.pdf#page=108), [CVSHEALTH_2022_10K.pdf p.110](../pdfs/CVSHEALTH_2022_10K.pdf#page=110)

### [ ] financebench_id_01107
**Q:** Has CVS Health reported any materially important ongoing legal battles from 2022, 2021 and 2020?

**Expected:** Yes, CVS Health has been involved in multiple ongoing legal battles. Some notable legal dispute areas for CVS are: (1) usual and customary pricing litigation: where it's claimed that CVSâs retail pharmacies overcharged for prescription drugs; (2) PBM litigation and investigations: where it's claimed that that rebate agreements between the drug manufacturers and PBMs caused inflated prices for certain drug products; and (3) controlled substances litigation: legal matters around opioids for which CVS has agreed to pay up to $4.3 billion to claimants in remediation and $625 million to attorneys and fees

**Pages:** [CVSHEALTH_2022_10K.pdf p.173](../pdfs/CVSHEALTH_2022_10K.pdf#page=173), [CVSHEALTH_2022_10K.pdf p.174](../pdfs/CVSHEALTH_2022_10K.pdf#page=174)

### [ ] financebench_id_01244
**Q:** Has CVS Health paid dividends to common shareholders in Q2 of FY2022?

**Expected:** Yes, CVS paid a $ 0.55 dividend per share every quarter in FY2022

**Pages:** [CVSHEALTH_2022_10K.pdf p.68](../pdfs/CVSHEALTH_2022_10K.pdf#page=68)

### [ ] financebench_id_00839
**Q:** Does Foot Locker's new CEO have previous CEO experience in a similar company to Footlocker?

**Expected:** Yes. She was previous CEO of Ulta Beauty which means she had to manage a large retail company that has brick and mortar + online business. So yes she was a CEO in a similar company to Foot Locker before this.

**Pages:** [FOOTLOCKER_2022_8K_dated_2022-08-19.pdf p.2](../pdfs/FOOTLOCKER_2022_8K_dated_2022-08-19.pdf#page=2)

### [ ] financebench_id_00822
**Q:** Were there any board member nominees who had substantially more votes against joining than the other nominees?

**Expected:** Yes, his name is Richard A. Johnson

**Pages:** [FOOTLOCKER_2022_8K_dated-2022-05-20.pdf p.2](../pdfs/FOOTLOCKER_2022_8K_dated-2022-05-20.pdf#page=2)

### [ ] financebench_id_04103
**Q:** What is the FY2019 cash conversion cycle (CCC) for General Mills? CCC is defined as: DIO + DSO - DPO. DIO is defined as: 365 * (average inventory between FY2018 and FY2019) / (FY2019 COGS). DSO is defined as: 365 * (average accounts receivable between FY2018 and FY2019) / (FY2019 Revenue). DPO is defined as: 365 * (average accounts payable between FY2018 and FY2019) / (FY2019 COGS + change in inventory between FY2018 and FY2019). Round your answer to two decimal places. Address the question by using the line items and information shown within the income statement and the balance sheet.

**Expected:** -3.7

**Pages:** [GENERALMILLS_2019_10K.pdf p.53](../pdfs/GENERALMILLS_2019_10K.pdf#page=53), [GENERALMILLS_2019_10K.pdf p.55](../pdfs/GENERALMILLS_2019_10K.pdf#page=55)

### [ ] financebench_id_03471
**Q:** By drawing conclusions from the information stated only in the statement of financial position, what is General Mills's FY2020 working capital ratio? Define working capital ratio as total current assets divided by total current liabilities. Round your answer to two decimal places.

**Expected:** 0.68

**Pages:** [GENERALMILLS_2020_10K.pdf p.50](../pdfs/GENERALMILLS_2020_10K.pdf#page=50)

### [ ] financebench_id_04854
**Q:** According to the information provided in the statement of cash flows, what is the FY2020 free cash flow (FCF) for General Mills? FCF here is defined as: (cash from operations - capex). Answer in USD millions.

**Expected:** $3215.00

**Pages:** [GENERALMILLS_2020_10K.pdf p.52](../pdfs/GENERALMILLS_2020_10K.pdf#page=52)

### [ ] financebench_id_10136
**Q:** We want to calculate a financial metric. Please help us compute it by basing your answers off of the cash flow statement and the income statement. Here's the question: what is the FY2022 retention ratio (using total cash dividends paid and net income attributable to shareholders) for General Mills? Round answer to two decimal places.

**Expected:** 0.54

**Pages:** [GENERALMILLS_2022_10K.pdf p.45](../pdfs/GENERALMILLS_2022_10K.pdf#page=45), [GENERALMILLS_2022_10K.pdf p.49](../pdfs/GENERALMILLS_2022_10K.pdf#page=49)

### [ ] financebench_id_00956
**Q:** Are JnJ's FY2022 financials that of a high growth company?

**Expected:** No, JnJ's FY2022 financials are not of a high growth company as sales grew by 1.3% in FY2022.

**Pages:** [JOHNSON_JOHNSON_2022_10K.pdf p.28](../pdfs/JOHNSON_JOHNSON_2022_10K.pdf#page=28)

### [ ] financebench_id_00669
**Q:** What drove gross margin change as of FY2022 for JnJ? If gross margin is not a useful metric for a company like this, then please state that and explain why.

**Expected:** For FY22, JnJ had changes in gross margin due to: One-time COVID-19 vaccine manufacturing exit related costs, Currency impacts in the Pharmaceutical segment, Commodity inflation in the MedTech and Consumer Health segments, partially offset by Supply chain benefits in the Consumer Health segment.

**Pages:** [JOHNSON_JOHNSON_2022_10K.pdf p.34](../pdfs/JOHNSON_JOHNSON_2022_10K.pdf#page=34)

### [ ] financebench_id_00711
**Q:** Roughly how many times has JnJ sold its inventory in FY2022? Calculate inventory turnover ratio for FY2022; if conventional inventory management is not meaningful for the company then state that and explain why.

**Expected:** JnJ sold its inventory 2.7 times in FY2022.

**Pages:** [JOHNSON_JOHNSON_2022_10K.pdf p.46](../pdfs/JOHNSON_JOHNSON_2022_10K.pdf#page=46), [JOHNSON_JOHNSON_2022_10K.pdf p.47](../pdfs/JOHNSON_JOHNSON_2022_10K.pdf#page=47)

### [ ] financebench_id_00651
**Q:** Is growth in JnJ's adjusted EPS expected to accelerate in FY2023?

**Expected:** No, rate of growth in adjusted EPS is expected to decelerate slightly from 3.6% in FY2022 to 3.5% in FY2023.

**Pages:** [JOHNSON_JOHNSON_2022Q4_EARNINGS.pdf p.1](../pdfs/JOHNSON_JOHNSON_2022Q4_EARNINGS.pdf#page=1)

### [ ] financebench_id_01484
**Q:** How did JnJ's US sales growth compare to international sales growth in FY2022?

**Expected:** US sales increased 3.0% vs international sales decline of 0.6%.

**Pages:** [JOHNSON_JOHNSON_2022Q4_EARNINGS.pdf p.2](../pdfs/JOHNSON_JOHNSON_2022Q4_EARNINGS.pdf#page=2)

### [ ] financebench_id_01488
**Q:** Which business segment of JnJ will be treated as a discontinued operation from August 30, 2023 onward?

**Expected:** The Consumer Health business segment will be treated as a discontinued operation from August 30, 2023 onward.

**Pages:** [JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf p.4](../pdfs/JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf#page=4)

### [ ] financebench_id_01490
**Q:** What is the amount of the gain accruing to JnJ as a result of the separation of its Consumer Health business segment, as of August 30, 2023?

**Expected:** JnJ will make a gain of approximately $20 billion from the separation of its Consumer Health business segment.

**Pages:** [JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf p.4](../pdfs/JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf#page=4)

### [ ] financebench_id_01491
**Q:** What is the amount of the cash proceeds that JnJ realised from the separation of Kenvue (formerly Consumer Health business segment), as of August 30, 2023?

**Expected:** JnJ realised $13.2 billion in cash proceeds from the separation of Kenvue.

**Pages:** [JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf p.4](../pdfs/JOHNSON_JOHNSON_2023_8K_dated-2023-08-30.pdf#page=4)

### [ ] financebench_id_01487
**Q:** Did JnJ's net earnings as a percent of sales increase in Q2 of FY2023 compared to Q2 of FY2022?

**Expected:** Yes, net earnings as a percent of sales increased from 20% in Q2 of FY2022 to 20.1% in Q2 of FY2023.

**Pages:** [JOHNSON_JOHNSON_2023Q2_EARNINGS.pdf p.10](../pdfs/JOHNSON_JOHNSON_2023Q2_EARNINGS.pdf#page=10)

### [ ] financebench_id_00299
**Q:** Which of JPM's business segments had the lowest net revenue in 2021 Q1?

**Expected:** Corporate. Its net revenue was -$473 million.

**Pages:** [JPMORGAN_2021Q1_10Q.pdf p.19](../pdfs/JPMORGAN_2021Q1_10Q.pdf#page=19)

### [ ] financebench_id_02119
**Q:** If JPM went bankrupted by the end by 2021 Q1 and liquidated all of its assets to pay its shareholders, how much could each shareholder get?

**Expected:** They could receive $66.56 per share.

**Pages:** [JPMORGAN_2021Q1_10Q.pdf p.6](../pdfs/JPMORGAN_2021Q1_10Q.pdf#page=6)

### [ ] financebench_id_00206
**Q:** Are JPM's gross margins historically consistent (not fluctuating more than roughly 2% each year)? If gross margins are not a relevant metric for a company like this, then please state that and explain why.

**Expected:** Since JPM is a financial institution, gross margin is not a relevant metric.

**Pages:** [JPMORGAN_2022_10K.pdf p.3](../pdfs/JPMORGAN_2022_10K.pdf#page=3)

### [ ] financebench_id_00394
**Q:** In 2022 Q2, which of JPM's business segments had the highest net income?

**Expected:** Corporate & Investment Bank. Its net income was $3725 million.

**Pages:** [JPMORGAN_2022Q2_10Q.pdf p.21](../pdfs/JPMORGAN_2022Q2_10Q.pdf#page=21)

### [ ] financebench_id_02049
**Q:** Looking at VaR, did the risk that JPM faced in the second fiscal quarter of 2023 decrease compared to the same period in the prior year?

**Expected:** Yes. It decreased.

**Pages:** [JPMORGAN_2023Q2_10Q.pdf p.85](../pdfs/JPMORGAN_2023Q2_10Q.pdf#page=85)

### [ ] financebench_id_10499
**Q:** What is Kraft Heinz's FY2019 inventory turnover ratio? Inventory turnover ratio is defined as: (FY2019 COGS) / (average inventory between FY2018 and FY2019). Round your answer to two decimal places. Please base your judgments on the information provided primarily in the balance sheet and the P&L statement.

**Expected:** 6.25

**Pages:** [KRAFTHEINZ_2019_10K.pdf p.50](../pdfs/KRAFTHEINZ_2019_10K.pdf#page=50), [KRAFTHEINZ_2019_10K.pdf p.52](../pdfs/KRAFTHEINZ_2019_10K.pdf#page=52)

### [ ] financebench_id_04412
**Q:** We need to calculate a reasonable approximation (or exact number if possible) of a financial metric. Basing your judgment by information plainly provided in the balance sheet and the P&L statement, what is Lockheed Martin's FY2020 asset turnover ratio? Asset turnover ratio is defined as: FY2020 revenue / (average total assets between FY2019 and FY2020). Round your answer to two decimal places.

**Expected:** 1.33

**Pages:** [LOCKHEEDMARTIN_2020_10K.pdf p.67](../pdfs/LOCKHEEDMARTIN_2020_10K.pdf#page=67), [LOCKHEEDMARTIN_2020_10K.pdf p.69](../pdfs/LOCKHEEDMARTIN_2020_10K.pdf#page=69)

### [ ] financebench_id_03031
**Q:** What is Lockheed Martin's FY2021 net working capital? Define net working capital as total current assets less total current liabilities. Answer in USD millions. Respond to the question by assuming the perspective of an investment analyst who can only use the details shown within the balance sheet.

**Expected:** $5818.00

**Pages:** [LOCKHEEDMARTIN_2021_10K.pdf p.68](../pdfs/LOCKHEEDMARTIN_2021_10K.pdf#page=68)

### [ ] financebench_id_03718
**Q:** What is Lockheed Martin's 2 year total revenue CAGR from FY2020 to FY2022 (in units of percents and round to one decimal place)? Provide a response to the question by primarily using the statement of income.

**Expected:** 0.4%

**Pages:** [LOCKHEEDMARTIN_2022_10K.pdf p.63](../pdfs/LOCKHEEDMARTIN_2022_10K.pdf#page=63)

### [ ] financebench_id_04171
**Q:** Basing your judgments off of the balance sheet, what is the year end FY2018 amount of accounts payable for MGM Resorts? Answer in USD millions.

**Expected:** $303.00

**Pages:** [MGMRESORTS_2018_10K.pdf p.57](../pdfs/MGMRESORTS_2018_10K.pdf#page=57)

### [ ] financebench_id_01254
**Q:** Has MGM Resorts paid dividends to common shareholders in FY2022?

**Expected:** Yes. MGM maintained 0.01$ per share annual dividend through out FY 2022.

**Pages:** [MGMRESORTS_2022_10K.pdf p.32](../pdfs/MGMRESORTS_2022_10K.pdf#page=32)

### [ ] financebench_id_00382
**Q:** Which region had the Highest EBITDAR Contribution for MGM during FY2022?

**Expected:** Las Vegas resorts contributed ~90% of company level EBITDAR during FY2022.

**Pages:** [MGMRESORTS_2022Q4_EARNINGS.pdf p.13](../pdfs/MGMRESORTS_2022Q4_EARNINGS.pdf#page=13)

### [ ] financebench_id_01911
**Q:** What was MGM's interest coverage ratio using FY2022 Adjusted EBIT as the numerator and annual Interest Expense as the denominator?

**Expected:** As adjusted EBIT is negative, coverage ratio is zero

**Pages:** [MGMRESORTS_2022Q4_EARNINGS.pdf p.14](../pdfs/MGMRESORTS_2022Q4_EARNINGS.pdf#page=14)

### [ ] financebench_id_01912
**Q:** Which region had the worst topline performance for MGM during FY2022?

**Expected:** MGM China experienced the worst topline performance amongst the other regions presented. Its revenue declined 44% in FY2022 whereas the other regions presented increased their revenues.

**Pages:** [MGMRESORTS_2022Q4_EARNINGS.pdf p.3](../pdfs/MGMRESORTS_2022Q4_EARNINGS.pdf#page=3), [MGMRESORTS_2022Q4_EARNINGS.pdf p.4](../pdfs/MGMRESORTS_2022Q4_EARNINGS.pdf#page=4)

### [ ] financebench_id_00407
**Q:** Which type of debt received the largest investment among the short term investments for MGM in H1 FY2023?

**Expected:** the biggest short term investment is in corporate bonds (almost 82% of the total investment)

**Pages:** [MGMRESORTS_2023Q2_10Q.pdf p.11](../pdfs/MGMRESORTS_2023Q2_10Q.pdf#page=11)

### [ ] financebench_id_04700
**Q:** What is the FY2016 COGS for Microsoft? Please state answer in USD millions. Provide a response to the question by primarily using the statement of income.

**Expected:** $32780.00

**Pages:** [MICROSOFT_2016_10K.pdf p.52](../pdfs/MICROSOFT_2016_10K.pdf#page=52)

### [ ] financebench_id_00552
**Q:** Has Microsoft increased its debt on balance sheet between FY2023 and the FY2022 period?

**Expected:** No. Microsoft decreased its debt by $2.5bn in FY 2023 vs FY 2022.

**Pages:** [MICROSOFT_2023_10K.pdf p.60](../pdfs/MICROSOFT_2023_10K.pdf#page=60)

### [ ] financebench_id_04458
**Q:** We want to calculate a financial metric. Please help us compute it by basing your answers off of the statement of income and the statement of cash flows. Here's the question: what is the FY2015 unadjusted EBITDA % margin for Netflix? Calculate unadjusted EBITDA using unadjusted operating income and D&A (from cash flow statement).

**Expected:** 5.4%

**Pages:** [NETFLIX_2015_10K.pdf p.40](../pdfs/NETFLIX_2015_10K.pdf#page=40), [NETFLIX_2015_10K.pdf p.42](../pdfs/NETFLIX_2015_10K.pdf#page=42)

### [ ] financebench_id_03282
**Q:** What is Netflix's year end FY2017 total current liabilities (in USD millions)? Base your judgments on the information provided primarily in the balance sheet.

**Expected:** $5466.00

**Pages:** [NETFLIX_2017_10K.pdf p.45](../pdfs/NETFLIX_2017_10K.pdf#page=45)

### [ ] financebench_id_04302
**Q:** We need to calculate a reasonable approximation (or exact number if possible) of a financial metric. Basing your judgment by information plainly provided in the statement of income, what is Nike's three year average of cost of goods sold as a % of revenue from FY2016 to FY2018? Answer in units of percents and round to one decimal place.

**Expected:** 55.1%

**Pages:** [NIKE_2018_10K.pdf p.46](../pdfs/NIKE_2018_10K.pdf#page=46)

### [ ] financebench_id_03531
**Q:** According to the details clearly outlined within the balance sheet, how much total current assets did Nike have at the end of FY2019? Answer in USD millions.

**Expected:** $16525.00

**Pages:** [NIKE_2019_10K.pdf p.54](../pdfs/NIKE_2019_10K.pdf#page=54)

### [ ] financebench_id_04080
**Q:** When primarily referencing the income statement and the statement of financial position, what is the FY2021 inventory turnover ratio for Nike? Inventory turnover ratio is defined as: (FY2021 COGS) / (average inventory between FY2020 and FY2021). Round your answer to two decimal places.

**Expected:** 3.46

**Pages:** [NIKE_2021_10K.pdf p.59](../pdfs/NIKE_2021_10K.pdf#page=59), [NIKE_2021_10K.pdf p.61](../pdfs/NIKE_2021_10K.pdf#page=61)

### [ ] financebench_id_01163
**Q:** Among operations, investing, and financing activities, which brought in the most (or lost the least) cash flow for Nike in FY2023?

**Expected:** Among the three, cash flow from operations was the highest for Nike in FY2023.

**Pages:** [NIKE_2023_10K.pdf p.62](../pdfs/NIKE_2023_10K.pdf#page=62)

### [ ] financebench_id_00080
**Q:** Does Paypal have positive working capital based on FY2022 data? If working capital is not a useful or relevant metric for this company, then please state that and explain why.

**Expected:** Yes. Paypal has a positive working capital of $ 1.6Bn as of FY2022 end.

**Pages:** [PAYPAL_2022_10K.pdf p.61](../pdfs/PAYPAL_2022_10K.pdf#page=61)

### [ ] financebench_id_04980
**Q:** What is the FY2021 capital expenditure amount (in USD billions) for PepsiCo? Respond to the question by assuming the perspective of an investment analyst who can only use the details shown within the statement of cash flows.

**Expected:** $4.60

**Pages:** [PEPSICO_2021_10K.pdf p.63](../pdfs/PEPSICO_2021_10K.pdf#page=63)

### [ ] financebench_id_01009
**Q:** What are the geographies that Pepsico primarily operates in as of FY2022?

**Expected:** As of FY2022, Pepsico primarily operates in the following geographies: North America, Latin America, Europe, Africa, Middle East, South Asia, Asia Pacific, Australia, New Zealand and China.

**Pages:** [PEPSICO_2022_10K.pdf p.4](../pdfs/PEPSICO_2022_10K.pdf#page=4), [PEPSICO_2022_10K.pdf p.5](../pdfs/PEPSICO_2022_10K.pdf#page=5)

### [ ] financebench_id_00735
**Q:** Has Pepsico reported any materially important ongoing legal battles from FY2022 and FY2021?

**Expected:** No, Pepsico is not involved in material legal battles.

**Pages:** [PEPSICO_2022_10K.pdf p.26](../pdfs/PEPSICO_2022_10K.pdf#page=26)

### [ ] financebench_id_01328
**Q:** What is the quantity of restructuring costs directly outlined in Pepsico's income statements for FY2022? If restructuring costs are not explicitly outlined then state 0.

**Expected:** Pepsico's restructuring costs in FY2022 amounted to $411 million .

**Pages:** [PEPSICO_2022_10K.pdf p.78](../pdfs/PEPSICO_2022_10K.pdf#page=78)

### [ ] financebench_id_03620
**Q:** What is the FY2022 unadjusted EBITDA less capex for PepsiCo? Define unadjusted EBITDA as unadjusted operating income + depreciation and amortization [from cash flow statement]. Answer in USD millions. Respond to the question by assuming the perspective of an investment analyst who can only use the details shown within the statement of cash flows and the income statement.

**Expected:** $9068.00

**Pages:** [PEPSICO_2022_10K.pdf p.62](../pdfs/PEPSICO_2022_10K.pdf#page=62), [PEPSICO_2022_10K.pdf p.64](../pdfs/PEPSICO_2022_10K.pdf#page=64)

### [ ] financebench_id_04481
**Q:** What is the FY2022 unadjusted EBITDA % margin for PepsiCo? Calculate unadjusted EBITDA using unadjusted operating income and D&A (from cash flow statement). Give a response to the question by relying on the details shown in the statement of cash flows and the P&L statement.

**Expected:** 16.5%

**Pages:** [PEPSICO_2022_10K.pdf p.62](../pdfs/PEPSICO_2022_10K.pdf#page=62), [PEPSICO_2022_10K.pdf p.64](../pdfs/PEPSICO_2022_10K.pdf#page=64)

### [ ] financebench_id_01482
**Q:** At the Pepsico AGM held on May 3, 2023, what was the outcome of the shareholder vote on the shareholder proposal for a congruency report by Pepsico on net-zero emissions policies?

**Expected:** The shareholder proposal for a congruency report by Pepsico on net-zero emissions policies was defeated.

**Pages:** [PEPSICO_2023_8K_dated-2023-05-05.pdf p.4](../pdfs/PEPSICO_2023_8K_dated-2023-05-05.pdf#page=4)

### [ ] financebench_id_00705
**Q:** By how much did Pepsico increase its unsecured five year revolving credit agreement on May 26, 2023?

**Expected:** $400,000,000 increase.

**Pages:** [PEPSICO_2023_8K_dated-2023-05-30.pdf p.2](../pdfs/PEPSICO_2023_8K_dated-2023-05-30.pdf#page=2)

### [ ] financebench_id_00882
**Q:** As of May 26, 2023, what is the total amount Pepsico may borrow under its unsecured revolving credit agreements?

**Expected:** Total amount Pepsico may borrow under unsecured revolving credit agreements = $8,400,000,000.

**Pages:** [PEPSICO_2023_8K_dated-2023-05-30.pdf p.2](../pdfs/PEPSICO_2023_8K_dated-2023-05-30.pdf#page=2)

### [ ] financebench_id_01474
**Q:** As of FY2023Q1, why did Pepsico raise full year guidance for FY2023?

**Expected:** Pepsico experienced a strong start to FY2023.

**Pages:** [PEPSICO_2023Q1_EARNINGS.pdf p.1](../pdfs/PEPSICO_2023Q1_EARNINGS.pdf#page=1)

### [ ] financebench_id_01476
**Q:** As of FY2023Q1, by how many percentage points did Pepsico raise full year guidance in respect of core constant currency EPS growth?

**Expected:** Pepsico raised full year guidance in respect of core constant currency EPS growth by 1 percentage point.

**Pages:** [PEPSICO_2023Q1_EARNINGS.pdf p.1](../pdfs/PEPSICO_2023Q1_EARNINGS.pdf#page=1)

### [ ] financebench_id_00302
**Q:** Did Pfizer grow its PPNE between FY20 and FY21?

**Expected:** Yes, change in PPNE was positive year over year

**Pages:** [PFIZER_2021_10K.pdf p.59](../pdfs/PFIZER_2021_10K.pdf#page=59)

### [ ] financebench_id_00702
**Q:** Were there any potential events that are not in Pfizer's standard business operations that substantially increased net income in 2019?

**Expected:** Yes, the gain on completion of Consumer Healthcare JV Transaction

**Pages:** [PFIZER_2021_10K.pdf p.57](../pdfs/PFIZER_2021_10K.pdf#page=57)

### [ ] financebench_id_02416
**Q:** What are three main companies acquired by Pfizer mentioned in this 10K report?

**Expected:** Trillium, Array, and Therachon

**Pages:** [PFIZER_2021_10K.pdf p.70](../pdfs/PFIZER_2021_10K.pdf#page=70), [PFIZER_2021_10K.pdf p.71](../pdfs/PFIZER_2021_10K.pdf#page=71)

### [ ] financebench_id_00283
**Q:** How much does Pfizer expect to pay to spin off Upjohn in the future in USD million?

**Expected:** 77.78

**Pages:** [Pfizer_2023Q2_10Q.pdf p.41](../pdfs/Pfizer_2023Q2_10Q.pdf#page=41)

### [ ] financebench_id_00724
**Q:** For Pfizer, which geographic region had the biggest drop in Q22023 year over year revenues (on a percentage basis)?

**Expected:** Developed Rest of the World

**Pages:** [Pfizer_2023Q2_10Q.pdf p.38](../pdfs/Pfizer_2023Q2_10Q.pdf#page=38)

### [ ] financebench_id_02419
**Q:** As of Q2'2023, is Pfizer spinning off any large business segments?

**Expected:** Yes, it's spinning off Upjohn.

**Pages:** [Pfizer_2023Q2_10Q.pdf p.41](../pdfs/Pfizer_2023Q2_10Q.pdf#page=41)

### [ ] financebench_id_00746
**Q:** Which debt securities are registered to trade on a national securities exchange under Ulta Beauty's name as of FY2023?

**Expected:** There are none

**Pages:** [ULTABEAUTY_2023_10K.pdf p.1](../pdfs/ULTABEAUTY_2023_10K.pdf#page=1)

### [ ] financebench_id_00521
**Q:** What are major acquisitions that Ulta Beauty has done in FY2023 and FY2022?

**Expected:** Ulta Beauty did not make any acquisitions in FY2023 and FY2022.

**Pages:** [ULTABEAUTY_2023_10K.pdf p.57](../pdfs/ULTABEAUTY_2023_10K.pdf#page=57)

### [ ] financebench_id_00601
**Q:** What drove the reduction in SG&A expense as a percent of net sales in FY2023?

**Expected:** Lower marketing expenses and leverage of incentive compensation due to higher sales. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.

**Pages:** [ULTABEAUTY_2023Q4_EARNINGS.pdf p.2](../pdfs/ULTABEAUTY_2023Q4_EARNINGS.pdf#page=2)

### [ ] financebench_id_00603
**Q:** What drove the increase in Ulta Beauty's merchandise inventories balance at end of FY2023?

**Expected:** Increase in Merchandise inventories balance was driven by the opening of 47 new stores. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.

**Pages:** [ULTABEAUTY_2023Q4_EARNINGS.pdf p.3](../pdfs/ULTABEAUTY_2023Q4_EARNINGS.pdf#page=3)

### [ ] financebench_id_00605
**Q:** What percent of Ulta Beauty's total spend on stock repurchases for FY 2023 occurred in Q4 of FY2023?

**Expected:** 36%. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.

**Pages:** [ULTABEAUTY_2023Q4_EARNINGS.pdf p.3](../pdfs/ULTABEAUTY_2023Q4_EARNINGS.pdf#page=3)

### [ ] financebench_id_00606
**Q:** Did Ulta Beauty's wages expense as a percent of net sales increase or decrease in FY2023?

**Expected:** Wages expense as a percent of net sales increased in FY2023. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.

**Pages:** [ULTABEAUTY_2023Q4_EARNINGS.pdf p.2](../pdfs/ULTABEAUTY_2023Q4_EARNINGS.pdf#page=2)

### [ ] financebench_id_00859
**Q:** Among all of the derivative instruments that Verizon used to manage the exposure to fluctuations of foreign currencies exchange rates or interest rates, which one had the highest notional value in FY 2021?

**Expected:** Cross currency swaps. Its notional value was $32,502 million.

**Pages:** [VERIZON_2021_10K.pdf p.85](../pdfs/VERIZON_2021_10K.pdf#page=85)

### [ ] financebench_id_02024
**Q:** As of FY 2021, how much did Verizon expect to pay for its retirees in 2024?

**Expected:** The estimated pension benefits were $1097 million, and the estimated health care and life insurance benefits were $862 million.

**Pages:** [VERIZON_2021_10K.pdf p.63](../pdfs/VERIZON_2021_10K.pdf#page=63), [VERIZON_2021_10K.pdf p.94](../pdfs/VERIZON_2021_10K.pdf#page=94)

### [ ] financebench_id_00216
**Q:** Does Verizon have a reasonably healthy liquidity profile based on its quick ratio for FY 2022? If the quick ratio is not relevant to measure liquidity, please state that and explain why.

**Expected:** No. The quick ratio was approximately 0.54 for Verizon. It indicated that Verizon does not have a healthy liquidity profile.

**Pages:** [VERIZON_2022_10K.pdf p.56](../pdfs/VERIZON_2022_10K.pdf#page=56)

### [ ] financebench_id_00215
**Q:** Is Verizon a capital intensive business based on FY 2022 data?

**Expected:** Yes. Verizon's capital intensity ratio was approximately 2.774729. This means that it took approximately $2.77 of assets to generate $1 of revenue and thus, Verizon can be considered capital intensive.

**Pages:** [VERIZON_2022_10K.pdf p.23](../pdfs/VERIZON_2022_10K.pdf#page=23), [VERIZON_2022_10K.pdf p.56](../pdfs/VERIZON_2022_10K.pdf#page=56)

### [ ] financebench_id_00566
**Q:** Has Verizon increased its debt on balance sheet between 2022 and the 2021 fiscal period?

**Expected:** No. Verizon's debt decreased by $229 million.

**Pages:** [VERIZON_2022_10K.pdf p.77](../pdfs/VERIZON_2022_10K.pdf#page=77)

### [ ] financebench_id_06247
**Q:** What is FY2018 days payable outstanding (DPO) for Walmart? DPO is defined as: 365 * (average accounts payable between FY2017 and FY2018) / (FY2018 COGS + change in inventory between FY2017 and FY2018). Round your answer to two decimal places. Please base your judgments on the information provided primarily in the statement of financial position and the P&L statement.

**Expected:** 42.69

**Pages:** [WALMART_2018_10K.pdf p.57](../pdfs/WALMART_2018_10K.pdf#page=57), [WALMART_2018_10K.pdf p.59](../pdfs/WALMART_2018_10K.pdf#page=59)

### [ ] financebench_id_04784
**Q:** Based on the information provided primarily in the statement of income, what is the FY2018 - FY2019 change in unadjusted operating income % margin for Walmart? Answer in units of percents and round to one decimal place.

**Expected:** 0.2%

**Pages:** [WALMART_2019_10K.pdf p.48](../pdfs/WALMART_2019_10K.pdf#page=48)

### [ ] financebench_id_06741
**Q:** What is the FY2018 - FY2020 3 year average unadjusted EBITDA % margin for Walmart? Define unadjusted EBITDA as unadjusted operating income + depreciation and amortization from the cash flow statement. Answer in units of percents and round to one decimal place. Calculate what was asked by utilizing the line items clearly shown in the P&L statement and the cash flow statement.

**Expected:** 6.2%

**Pages:** [WALMART_2020_10K.pdf p.51](../pdfs/WALMART_2020_10K.pdf#page=51), [WALMART_2020_10K.pdf p.56](../pdfs/WALMART_2020_10K.pdf#page=56)

