# Clinical glossary for nonclinical readers

Synthetic data. Clinically unreviewed.

This glossary explains selected clinical words, abbreviations, medicines, devices and units used in the SynthICU documentation and documented chart labels. **A familiar clinical label does not mean that the simulator represents the full condition, treatment or assessment.** The glossary is a reading aid, not a prescribing guide, diagnostic tool or statement of clinical validation. It introduces no doses, thresholds, treatment rules or adopted policies.

Clinical definitions below are deliberately short. The [dictionary](../DICTIONARY.md) supplies the release vocabulary and units. Definitions here are reading cautions, not proof of complete implementation or clinical validation.

UK spelling and medicine names are used. Common US aliases are identified where useful. A generic medicine name does not select a brand, formulation, concentration, salt convention or product-specific protocol. Abbreviations can have other meanings elsewhere; retain the surrounding clinical context.

## Chart vocabulary

This glossary lists the terms in the documented prose, and the chart may show labels that it does not list.

A documented label is not proof that every chart surface displays it. This glossary is not an exhaustive label inventory.

### Devices, procedures and bedside entries

Existing entries below cover ICU, ETT, tracheostomy, NIV, CPAP, HFNC, PEEP, CRRT, CVC, NG/NJ tubes and the main clinical assessments.

| Term or chart label | One-line plain meaning |
| --- | --- |
| **Central line waveform check** (`cvc_waveform_check`) | A recorded check of a pressure trace from a central venous catheter; the dictionary describes a venous-waveform check before its first noradrenaline use, not a guarantee of all line checks. |
| **NG film read** (`ng_film_read`) | A recorded interpretation of a chest X-ray for the position of a nasogastric tube. |
| **CRRT circuit prime** | Preparing a new kidney-support circuit by filling it before use; the documented circuit event is distinct from the amount of treatment delivered. |
| **CRRT circuit end** | The recorded end of that kidney-support circuit, which does not by itself establish kidney recovery. |
| **Pleural fluid** and **pleural appearance** | Fluid from the space around a lung, with appearance describing how the sampled fluid looks. [NHS inform: pleurisy (including pleural effusion)][chart-chest-drain] |
| **Pleural tap / aspiration** | Removing a sample or amount of fluid from the space around a lung through a needle or small tube. |
| **Chest-drain air leak / bubbling** | Air passing through a chest drainage system; bubbling alone does not identify whether the source is the patient or a connection. [NHS Education for Scotland][chart-drain-checks] |
| **Chest-drain swing** | Movement of fluid in the drainage tubing with breathing, recorded here as a yes/no observation rather than a complete drain assessment. |
| **LP** - lumbar puncture | Taking a sample of fluid from the lower-back spinal space using a needle. [NHS patient information][chart-lp] |
| **CSF** - cerebrospinal fluid | Fluid surrounding the brain and spinal cord, which can be sampled for laboratory tests. [NHS patient information][chart-lp] |
| **PCR** - polymerase chain reaction | A laboratory method that detects selected genetic material; the dictionary's `csf_viral_pcr` label refers to a viral test on CSF. |
| **Cardiac arrest** and **arrest rhythm** | Cardiac arrest means loss of effective heart pumping; an arrest-rhythm entry records the heart's electrical rhythm during that event. [Resuscitation Council UK][chart-defibrillation] |
| **Defibrillation** | An electrical shock intended to restore a suitable heart rhythm in a shockable rhythm; a charted shock does not establish successful resuscitation. [Resuscitation Council UK][chart-defibrillation] |
| **ECMO referral** and **ECMO decision** | A request for assessment by an extracorporeal membrane oxygenation service and its recorded response, neither of which establishes that ECMO began. |
| **Family meeting** | A documented discussion with family, whose recorded purpose is separate from any subsequent clinical decision. |
| **Comfort care** and **comfort check** | Care focused on relief of distress and a recorded symptom check; neither phrase alone describes every treatment being given or stopped. |
| **Death verified** | A recorded verification that the person has died, distinct from the time a record becomes visible. |
| **Circulation, gut or inhaler restart review** | A recorded review of whether a held usual medicine can restart; the review and a later administration are separate records. |

### Blood tests and chart headings

| Term or chart label | One-line plain meaning |
| --- | --- |
| **WCC** - white cell count | The concentration of white blood cells in a blood sample; the count alone does not identify the cause of illness. [NHS blood-count reference][chart-wcc] |
| **Neutrophils** | A type of white blood cell involved in defence against infection; a neutrophil count is one part of a full blood-count result. [NHS laboratory reference][chart-neutrophils] |
| **CRP** - C-reactive protein | A protein measured in blood as a non-specific marker of inflammation; the result alone does not identify its cause or location. [NHS laboratory reference][chart-crp] |
| **GI** - gastrointestinal | Relating to the digestive tract, including the stomach and intestines; here it is part of the chart's “GI, renal and glucose” tab name. [NHS inform: indigestion][chart-gi] |

### Scores, flags and result language

| Term or chart label | One-line plain meaning |
| --- | --- |
| **GCS eye, verbal and motor** | The three Glasgow Coma Scale response components; a total does not retain all the information in the separate responses. [Official GCS reference][gcs] |
| **T**, **2T–10T** in GCS | This project's tube notation: verbal response is untestable and the displayed total is eye plus motor followed by T; show the text rather than interpreting the stored numeric total as consciousness. [Dictionary](../DICTIONARY.md#reading-the-fields) |
| **CAM-ICU unassessable** | The delirium assessment cannot be completed at that observation; this is not a negative assessment. |
| **H / ↑** and **L / ↓** | High and low flags against the laboratory row's supplied reference limits, not new diagnoses or independently chosen clinical thresholds. |
| **Not flagged** | No abnormal flag is supplied; this also covers rows with no reference range or no numeric result, so it is not proof of normality. |
| **S / R** in susceptibility | Susceptible and resistant results for a named organism and antimicrobial; this glossary supplies no prescribing rule. |
| **No growth** | No organism growth was reported for that culture result; this does not exclude infection. |
| **Preliminary, final and amended result** | Stages of reporting that must be read with their own availability times and any explicit correction links. |
| **Working / confirmed condition** | The recorded verification of a diagnosis; it is separate from whether the condition is active or resolved. |
| **Active / resolved condition** | The condition's recorded clinical state; missing entries do not establish that a condition is absent. |
| **No known drug allergies** | An explicit recorded allergy-history statement, which must not be inferred from an absent allergy table or empty display. |

### Medicines by class and route

The medicine table later in this glossary already groups documented examples as vasopressors, sedatives, opioids, antibiotics, anticoagulants, corticosteroids, diuretics and insulin. These are explanatory clinical classes. The project's descriptive dictionary does **not** provide drug classes, and no class is written back to the chart or used to infer a prescription. A class does not establish dose equivalence.

| Term or chart label | One-line plain meaning |
| --- | --- |
| **PPI** - proton pump inhibitor; **omeprazole** | A class of medicines that reduce stomach acid; omeprazole is one member and is named in the chart. [NHS medicine reference][chart-omeprazole] |
| **IV** - intravenous | Given into a vein. |
| **SC** - subcutaneous | Given into tissue under the skin. |
| **Oral** | Given by mouth. |
| **Enteral** | Given through the gastrointestinal tract; the recorded route must distinguish oral use from a particular feeding tube where supplied. |
| **Inhaled** | Delivered through the breathing route; the dictionary uses this route for the oxygen prescription. |
| **Regular** | A prescription for repeated scheduled doses; an empty chart cell alone does not prove a missed dose. |
| **PRN** - as required | A prescription permitting use when required under its stated instructions, rather than at a fixed schedule. |
| **Once** | A prescription for a single administration, separate from evidence that it was actually given. |
| **Infusion** | Delivery over time, with the recorded rate, route and known start/end read together. |
| **Protocol** | A prescription linked to a named set of instructions; the label is not evidence that each step occurred. |
| **PCA** - patient-controlled analgesia | Analgesia delivered by a programmed pump that allows the patient to request a dose. |
| **VRIII / `vriii_unit`** | Variable-rate intravenous insulin infusion / this project's named unit insulin protocol; the key supplies no dose or titration instruction here. |
| **Oxygen target / `spo2_target`** | The prescription's intended oxygen-saturation range, separate from the patient's measured SpO2. |
| **Hold / withheld** | A recorded pause or decision not to give medicine; distinguish it from stopping the prescription. |
| **Omission / missed dose** | A scheduled dose explicitly recorded as not given, with its stated reason. |
| **Nil by mouth** | A recorded restriction on oral intake, not proof that all other routes or all medicines are prohibited. |
| **Route unavailable** | The prescribed way of giving the medicine was not available for that dose. |
| **Enteral not tolerated** | A recorded problem tolerating administration through the gastrointestinal tract. |
| **Round / own clock** | The project's two prescription schedule labels: shared medication-round timing or timing specific to the prescription. |
| **Completed (planned end)** | The planned prescription end has passed; the label is not evidence of an actual stopping event. |
| **S, E, ✓, L beside a giving** | Chart-specific timing marks for start dose, early, on time and late; these are not the susceptibility S/R codes. |

### Exact unit spellings and chart timing

Use the unit and route on the row. A dictionary default is not a substitute for them. The entries below explain spelling and dimensions, without introducing dosing conversions.

| Term or chart label | One-line plain meaning |
| --- | --- |
| **FiO2** | Fraction of inspired oxygen: the project's dictionary specifies a fraction, so 0.4 means 40%; the chart documentation says it does not convert the stored fraction. |
| **`mm[Hg]` / mmHg** | Stored/display spellings for millimetres of mercury, a pressure unit. |
| **kPa** | Kilopascals, a pressure unit distinct from mmHg. |
| **cmH2O** | Centimetres of water, a pressure unit commonly used for respiratory support. |
| **µmol/L / micromol/L** | Micromoles per litre, a concentration unit distinct from mmol/L. |
| **mmol/L** | Millimoles per litre, a concentration unit whose prefix must be preserved. |
| **`ug/mL` / microgram per mL** | Micrograms of medicine in each millilitre of solution, not a delivery rate. |
| **mg/mL** | Milligrams in each millilitre of solution, not the same unit as micrograms per millilitre. |
| **U/mL** | Medicine activity units in each millilitre, specific to the named medicine. |
| **U, U/h, U/min** | Medicine units, units per hour and units per minute; the dictionary uses these for insulin or vasopressin, not blood-component counts. |
| **U/L** on an enzyme result | Enzyme activity units per litre, distinct from a medicine administration rate. |
| **`unit` on a blood product** | A unit of the named blood component, not a medicine activity unit or a fixed universal volume. |
| **mL, L, mL/h** | Millilitres, litres and millilitres per hour: volume and volume rate are different quantities. |
| **kg / per kg** | Kilograms / an amount normalised to body mass; preserve the explicitly recorded weight basis. |
| **cm** | Centimetres, used for height in the dictionary's fixed patient fields. |
| **h / min / s** | Hours, minutes and seconds; retain the recorded time basis. |
| **No displayed unit** | Scores, pH, ratios and fractional FiO2 can have no displayed unit; a blank unit does not make a missing value zero. |
| **UTC** - Coordinated Universal Time | The chart's time standard; the dictionary describes source timestamps as UTC even when no zone is written. |
| **Due time** | The time a scheduled dose was expected, separate from the time it was given and the time its record became visible. |
| **◇ / □ on the medication chart** | A scheduled due-dose mark / an explicitly recorded missed-dose mark in the chart. |
| **? at an infusion end** | The end is unknown in the available record; the mark does not prove that the infusion continued. |
| **Correction / supersession** | A later available record explicitly replaces an earlier entry; similar times or names alone do not create that link. |

## Scores screens and clinical conditions

| Term | Plain meaning | Reading the simulator documentation |
| --- | --- | --- |
| **ICU** - intensive care unit | A hospital area providing close monitoring and support for critically ill people. **ITU**, intensive therapy unit, is another UK term. | The documented scope is general adult ICU, not all specialist critical care. [NHS intensive care guide][nhs-glossary] |
| **NEWS2** - National Early Warning Score 2 | A system combining bedside physiological observations to help identify deterioration. It is not a diagnosis. | Use the explicitly named score and input rules. A computed value does not establish an appropriate clinical response or validate the model's oxygen-policy choices. Royal College of Physicians |
| **SOFA** - organ failure assessment | A score summarising dysfunction across organ systems. The 1996 name was **Sepsis-related Organ Failure Assessment**; **Sequential Organ Failure Assessment** followed in 1998. **SOFA 1996** identifies the earlier version. | The suite's reference definitions specify SOFA 1996 for the sepsis calculation. Do not silently substitute SOFA-2. See Vincent et al. (1996), the original SOFA score, and [Ranzani et al. (2025), SOFA-2](https://jamanetwork.com/journals/jama/fullarticle/2840822). |
| **SOFA-2** | An updated organ-dysfunction score with revised criteria and representation of contemporary organ support. | It is a distinct version, not another spelling of SOFA 1996. Its presence in an answer or review does not settle unresolved input, timing or interpretation rules. See [Ranzani et al. (2025), SOFA-2](https://jamanetwork.com/journals/jama/fullarticle/2840822). |
| **GCS** - Glasgow Coma Scale | An assessment of responsiveness using eye, verbal and motor responses. A total score is a summary of those components. | Sedation, intubation and an untestable component matter. Do not infer a full neurological examination or convert GCS into RASS by assumption. [Official GCS reference][gcs] |
| **RASS** - Richmond Agitation Sedation Scale | A structured assessment of agitation and level of arousal or sedation. | An observation, a desired sedation level and a model-generated proxy are different things. RASS is not a pain score or a delirium diagnosis. [Assessment resources][delirium] |
| **CAM-ICU** - Confusion Assessment Method for the Intensive Care Unit | A structured delirium assessment. Whether someone can be assessed is distinct from the assessment result. | The reported proxy compresses the clinical assessment. Unassessable does not mean negative, and a positive entry does not establish a completed management plan. [Assessment resources][delirium] |
| **Delirium** | An acute, often fluctuating disturbance of attention and awareness. It need not present as agitation. | A generated episode or screening entry does not establish its cause, full assessment or clinical recovery. |
| **AKI** - acute kidney injury | A sudden deterioration in kidney function. | A label, creatinine result, urine observation and recovery judgement are separate pieces of evidence. See [KDIGO 2012 AKI guideline](https://kdigo.org/wp-content/uploads/2016/10/KDIGO-2012-AKI-Guideline-English.pdf). |
| **KDIGO** - Kidney Disease Improving Global Outcomes | The organisation behind widely used kidney guidance; in an AKI calculation, the name usually refers to its definition and staging framework. It is not the name of a single blood test. | The suite's creatinine and urine-based staging rules, baseline choice and historical-stage persistence remain distinct contracts. A new external guideline does not automatically replace the project's chosen version. KDIGO reference |
| **ARDS** - acute respiratory distress syndrome | Serious acute lung injury with impaired oxygen transfer, not fully explained by heart failure or fluid overload. | The suite's documentation distinguishes Berlin and global ARDS definitions. An oxygen ratio alone is not the entire diagnosis; naming a definition does not adopt new criteria. See the ARDS Definition Task Force's Berlin Definition (2012) and the New Global Definition of ARDS (2024). |
| **COPD** - chronic obstructive pulmonary disease | A group of chronic lung conditions that obstruct airflow. | A comorbidity label or usual medicine is not a complete COPD admission or treatment model. This label does not establish a complete generated admission pathway. |
| **Sepsis** | Life-threatening organ dysfunction associated with the body's abnormal response to infection. **Septic shock** is a severe form involving circulatory, cellular and metabolic disturbance. | A historical criterion met by a time and a current state at that time are not equivalent. An antibiotic entry alone does not establish either diagnosis. See [Singer et al. (2016), Sepsis-3](https://jamanetwork.com/journals/jama/fullarticle/2492881). |
| **DKA** - diabetic ketoacidosis | A serious complication of insufficient insulin, with ketone accumulation and acidosis. | A recorded episode, a calculated resolution label and an actual insulin transition are separate. Stopping insulin does not itself demonstrate resolution. See [JBDS 02, Management of DKA in Adults (March 2023)](https://abcd.care/resource/current/jbds-02-management-diabetic-ketoacidosis-adults). |
| **Hypoglycaemia and hyperglycaemia** | Low and high blood glucose, respectively. | A changed insulin rate or monitoring schedule does not establish that a complete hypoglycaemia-rescue episode is modelled. No glucose cut-off is defined here. |
| **VTE** - venous thromboembolism | Blood clots forming in veins, including **DVT**, deep-vein thrombosis, and **PE**, pulmonary embolism, when a clot travels to the lungs. **Prophylaxis** means prevention rather than treatment of an established clot. | Pharmacological prevention, mechanical prevention and treatment-dose anticoagulation are not interchangeable representations. |
| **HIT** - heparin-induced thrombocytopenia | An immune reaction associated with heparin that can reduce platelet counts and cause thrombosis. | Not every low platelet count means HIT. The recognised-HIT pathway is distinct from general anticoagulant changes. [British Society for Haematology guideline][hit] |

## Measurements tests and nutrition

| Term | Plain meaning | Reading the simulator documentation |
| --- | --- | --- |
| **Blood gas**, **ABG** and **VBG** | A blood-gas test measures acid–base and gas-related quantities. ABG means arterial blood gas; VBG means venous blood gas. | The specimen type, collection time and individual result availability matter. Arterial and venous oxygen measurements are not interchangeable. [NHS intensive care guide][nhs-glossary] |
| **pH**, **acidosis** and **bicarbonate** | pH describes acidity or alkalinity. Acidosis is a process tending to increase acidity; **acidaemia** means low blood pH. Bicarbonate is part of the body's acid–base buffer system and a reported blood-gas or laboratory quantity. | Distinguish a measured value from a calculated value and a condition label. Bicarbonate can also name a medicine or solution; context must say which. |
| **BP**, **SBP**, **DBP** and **MAP** | Blood pressure; systolic blood pressure during heart contraction; diastolic blood pressure between contractions; and mean arterial pressure, a measure of arterial pressure averaged across the cardiac cycle. | MAP is not simply the arithmetic average of SBP and DBP. A pressure reading is not a direct measurement of blood flow or organ perfusion. |
| **Shock index** | A calculated ratio of heart rate to systolic blood pressure. | The input units, timing and validity matter. The name does not make the ratio a diagnosis of shock or a treatment instruction. |
| **Lactate** | A metabolite measured in blood that can inform assessment of illness and perfusion in context. | A raised value is not specific to sepsis. A change between results depends on the chosen measurements and clocks, not only subtraction. Questions about its timing remain unresolved. |
| **Anion gap** | A calculated difference between selected measured positive and negative ions, used in acid–base assessment. | The formula and selected specimens matter. Values close in time need not come from the same specimen or analyser. The suite uses Na − (Cl + HCO3), without potassium. This is the suite's specified convention, not a universal formula. |
| **Corrected sodium** | An estimate of sodium adjusted for the effect of hyperglycaemia using a specified formula. **Katz** and **Hillier** name different correction approaches. | It is not a separately measured sodium result. The suite uses Katz, with Hillier retained as a boundary alternative; this glossary does not alter that selection or resolve limited input coverage. Katz (1973) and Hillier et al. (1999) describe the distinct corrections. |
| **Electrolytes** | Charged substances in body fluids, including sodium, potassium, magnesium, calcium, chloride and phosphate. | A replacement entry does not establish full fluid, electrolyte or monitoring accounting. **Ionised calcium** is unbound calcium, reported as a concentration, not the same measurement as total calcium. |
| **Creatinine** and **CrCl** - creatinine clearance | Creatinine is a waste substance measured when assessing kidney function. CrCl expresses clearance of creatinine; it may be measured or estimated. **Cockcroft–Gault** is one estimating equation. | A CrCl estimate is not a direct measurement of all kidney function or drug clearance. Preserve the named equation, units and weight basis; do not infer a dosing rule. See [KDIGO 2012 AKI guideline](https://kdigo.org/wp-content/uploads/2016/10/KDIGO-2012-AKI-Guideline-English.pdf). |
| **eGFR** - estimated glomerular filtration rate | An estimate of the rate at which the kidneys filter blood, derived from a specified equation. | eGFR and CrCl are not interchangeable labels. Retain any body-surface-area normalisation and do not infer an individual drug-clearance or dosing rule. |
| **FBC** - full blood count | A blood test reporting blood-cell measurements, including red cells, white cells and platelets. **CBC**, complete blood count, is a common US label for this test family. | A panel name does not establish that every component was measured or became available together. |
| **Hb** - haemoglobin | The oxygen-carrying protein in red blood cells; an Hb result usually reports its concentration. **Platelets** are blood components involved in clotting; a platelet count measures their concentration, whereas a platelet component is a transfusion product. | Hb concentration is not oxygen saturation. A transfusion record does not by itself establish a later specimen or clinical reassessment. |
| **APTT** - activated partial thromboplastin time | A laboratory clotting-time test; **aPTT** is the same abbreviation with different capitalisation. | A time result and a laboratory-normalised ratio are different quantities. Neither a result nor a circuit entry alone establishes systemic anticoagulant coverage. |
| **INR** - international normalised ratio | A standardised ratio derived from a prothrombin-time clotting test. | It is a ratio, not a duration in seconds or a complete bleeding-risk assessment. |
| **Culture and susceptibility** | A culture looks for growth of microorganisms from a specimen. Susceptibility testing assesses an organism's response to antimicrobial medicines. | Collection, preliminary findings, final findings and amendments are distinct. A culture result is not automatically proof of the cause of illness or an adopted treatment choice. |
| **POC** - point of care | Testing performed near the patient rather than solely through a central laboratory pathway. | Bedside location does not mean instant chart availability or automatic precedence over a laboratory result. |
| **CT**, **CXR** and **ECG** | Computed tomography; chest X-ray; and electrocardiogram, a recording of the heart's electrical activity. | In these briefs, CT is an imaging event, not a treatment abbreviation. Image acquisition, report availability and subsequent action have different clocks. |
| **Enteral nutrition** and **PN** - parenteral nutrition | Enteral feeding uses the gastrointestinal tract, often through a tube. PN delivers nutrients into a vein. | Stopping tube feeding does not establish safe swallowing, adequate oral intake or PN provision. A feed's fluid volume is not its energy or protein content. [NHS intensive-care guide reference][nhs-intensive-care] |
| **Refeeding risk** | Risk of harmful metabolic and electrolyte shifts when nutrition is introduced after significant undernutrition. | A risk flag or restricted escalation is not a complete nutrition or prevention plan. |
| **Fluid balance** | Recorded fluid intake minus recorded fluid output over a stated interval. **Bolus** means a discrete administration rather than an ongoing rate. | Prescribed fluid is not necessarily delivered fluid; a charted balance is not a closed whole-body water budget. **Carrier fluid** accompanies an infused medicine and is distinct from its drug amount. **Crystalloid** is a fluid containing dissolved small substances such as salts; it is not plasma or another blood component. |

## Medicines and administration language

The examples below explain selected medicine names, not a recommended formulary. Drug classes can overlap; members of a class are not automatically dose-equivalent. A prescription is an intention, while an administration records giving. **IV** means intravenous, into a vein; **SC** means subcutaneous, under the skin; **oral** means by mouth. **PRN** means “as required”, not a fixed administration schedule. These expansions are for reading existing text, not prescribing shorthand.

| Term or medicine | Plain meaning | Reading the simulator documentation |
| --- | --- | --- |
| **Vasoactive medicine**, **vasopressor** and **inotrope** | Vasoactive medicines affect circulatory function. A vasopressor raises blood pressure through vascular effects; a positive inotrope increases the force of heart contraction. A medicine can have both effects. | A pressure response is not a measurement of cardiac output or tissue perfusion. The model represents selected pressors, not comprehensive inotropic support. [NHS intensive-care guide reference][nhs-intensive-care] |
| **Noradrenaline** | A vasoactive medicine also called **norepinephrine**, the common US name. | These names identify the same active substance, not different medicines. Base and salt expressions still need their stated convention. [Manufacturer leaflet][noradrenaline] |
| **Adrenaline** | A vasoactive medicine also called **epinephrine**, the common US name. | Alias equivalence does not establish identical products, concentrations or uses. [MHRA substance reference][adrenaline] |
| **Vasopressin** and **metaraminol** | Medicines with vasopressor effects. Vasopressin is also a naturally occurring hormone. | A simulated start, stop or temporary bridge does not establish an individualised escalation strategy. [metaraminol product reference][metaraminol] |
| **NE in vasoactive calculations** | NE can mean norepinephrine itself or a noradrenaline-equivalent dose comparison. In the suite's vasoactive calculations, the conversion factors concern the latter. | Read the named calculation and drug context. An equivalent is not another administered medicine, a universal potency conversion or permission to invent a missing factor. |
| **Diuretic** and **furosemide** | A diuretic increases urine production; furosemide is one such medicine. | A dose or urine response does not establish full renal recovery, fluid responsiveness or complete fluid accounting. [NHS medicine reference][furosemide] |
| **Hydrocortisone** | The medicine form of cortisol, a corticosteroid hormone. | A steroid entry does not establish a complete endocrine assessment or a universal rule for starting or stopping it. |
| **Sedation**, **analgesia** and **neuromuscular blockade** | Sedation reduces arousal; analgesia relieves pain; neuromuscular blockade suppresses skeletal-muscle movement. | They are different effects. Immobility does not establish unconsciousness or pain relief. A missing pain score does not establish adequate analgesia. |
| **Propofol** and **midazolam** | Medicines used for sedation. Midazolam is a benzodiazepine; propofol is an intravenous anaesthetic. | Their presence does not establish individual titration or a clinically validated relationship between dose, GCS and RASS. [NHS information on general anaesthesia][sedative-reference] |
| **Opioids**, including **morphine**, **fentanyl** and **alfentanil** | A class of medicines used for pain relief; these are different active substances within it. | Do not infer equivalent doses, routes, durations or product restrictions from class membership. Prolonged alfentanil applicability remains product-specific. [Alfentanil manufacturer reference][alfentanil] |
| **Paracetamol** | A medicine used for pain and fever; **acetaminophen** is the common US name. | The aliases denote the same active substance. This glossary does not resolve product, weight-band or risk-factor questions. [FDA reference][paracetamol] |
| **PCA** - patient-controlled analgesia | A delivery technique allowing the patient to request analgesia through a programmed pump. A lockout is a programmed limit on repeat delivery. | A request, a recorded pump total and an administered amount are different quantities. A technique endpoint does not establish physical catheter removal. |
| **Antimicrobial**, **antibiotic**, **vancomycin** and **meropenem** | Antimicrobial is the broader term for medicines acting against microorganisms. Antibiotics act against bacteria; vancomycin and meropenem are distinct antibiotics. | A course, a culture, a drug-level sample and a susceptibility result are not interchangeable. Drug names do not settle renal adjustment or product-specific dosing. |
| **Anticoagulant**, **heparin**, **enoxaparin** and **argatroban** | Anticoagulants reduce blood clotting. Enoxaparin is a low-molecular-weight heparin; argatroban is a different anticoagulant, a direct thrombin inhibitor. **UFH** means unfractionated heparin; **LMWH** means low-molecular-weight heparin. | Identify the medicine, route and purpose. Systemic prophylaxis, systemic treatment and anticoagulation of a renal circuit are not equivalent. [Argatroban manufacturer reference][argatroban] |
| **Regional citrate anticoagulation** | Citrate reduces clotting within an extracorporeal circuit by binding calcium. “Regional” distinguishes the circuit-directed technique from systemic anticoagulation. | It is not automatically systemic VTE prevention. Circuit and systemic calcium measurements must not be treated as the same sample. |
| **Insulin**, **basal insulin**, **FRIII** and **VRIII** | Insulin is a hormone and medicine that regulates glucose. Basal insulin provides background insulin activity. FRIII means fixed-rate intravenous insulin infusion; VRIII means variable-rate intravenous insulin infusion. In the cited JBDS DKA pathway, FRIII applies during DKA treatment; VRIII may follow, for example if the person cannot yet eat and drink. | “Basal” does not identify a particular product. The presence of an IV or SC entry does not establish a complete individual regimen or successful transition. See [JBDS 02, Management of DKA in Adults (March 2023)](https://abcd.care/resource/current/jbds-02-management-diabetic-ketoacidosis-adults). |
| **Glucose**, **dextrose** and **substrate fluid** | Glucose is a sugar; dextrose commonly names glucose in medicinal preparations. In insulin documentation, substrate refers to a supporting glucose or carbohydrate source. | A glucose result, a glucose-containing infusion and nutrition delivery are different records. A positive feed rate is not proof of carbohydrate sufficiency. |
| **Red cells**, **plasma**, **cryoprecipitate** and **transfusion** | Red cells carry oxygen; plasma contains soluble blood components including clotting proteins; cryoprecipitate is a plasma-derived component rich in certain clotting proteins. Transfusion administers blood components. | A red-cell unit is a blood-product quantity, not a medicine activity unit. Representation of a coagulation abnormality does not establish a complete transfusion or major-haemorrhage model. |

## Respiratory renal and vascular devices

| Term | Plain meaning | Reading the simulator documentation |
| --- | --- | --- |
| **Ventilator** and **invasive ventilation** | A ventilator supports breathing. Invasive ventilation delivers that support through a tube in the windpipe. | A ventilator setting is not a complete model of lung mechanics, comfort, airway safety or delivered support. [NHS intensive care guide][nhs-glossary] |
| **ETT** - endotracheal tube and **intubation** | An ETT passes through the mouth or nose into the windpipe. Intubation is placing the tube; **extubation** is removing it. | Extubation is distinct from a successful breathing assessment, a planned removal or the closure of a device record. [NHS intensive care guide][nhs-glossary] |
| **Tracheostomy** and **decannulation** | A tracheostomy provides an opening into the windpipe through the neck, usually with a tube. Decannulation means removal of that tube in this context. | Leaving a ventilator while retaining a tracheostomy is not decannulation or proof of complete airway clearance. [NHS intensive care guide][nhs-glossary] |
| **NIV** - non-invasive ventilation | Breathing support delivered without an invasive airway, commonly through a mask. | A represented pressure and response do not establish complete leak correction, comfort assessment or individual optimisation. [NHS intensive-care guide reference][nhs-intensive-care] |
| **CPAP** - continuous positive airway pressure | Support maintaining positive airway pressure throughout the breathing cycle. | CPAP can be delivered through different interfaces; it is not interchangeable with every NIV or invasive-ventilator mode. The named device and mode matter. |
| **HFNC** - high-flow nasal cannula | A nasal system delivering high-flow, usually warmed and humidified, gas with a controlled oxygen mixture. **HFNO**, high-flow nasal oxygen, is related terminology. | Flow and inspired oxygen concentration are separate settings. HFNC is not simply another name for low-flow nasal oxygen or mask ventilation. |
| **PEEP** - positive end-expiratory pressure | Pressure maintained at the end of expiration during respiratory support. | PEEP is a pressure, not an oxygen percentage or a tidal volume. A set value does not establish actual alveolar pressure or complete lung protection. |
| **Tidal volume**, **weaning** and **SBT** | Tidal volume is the volume of one breath. Weaning is reducing dependence on ventilation. SBT means spontaneous breathing trial, an assessment of breathing with reduced assistance. | A passed trial, ventilator liberation, extubation and decannulation are different events. A volume setting does not prove pressure-limited ventilation. |
| **Prone positioning** | Positioning a person face down. | A position flag is not evidence of a complete positioning procedure or a new rule about when it should be used. |
| **ECMO** and **VA-ECMO** | Extracorporeal membrane oxygenation uses an external circuit for gas exchange. Veno-arterial ECMO also supports circulation. | A score's reference to this support does not establish that a complete ECMO treatment pathway is generated. |
| **RRT** and **CRRT** | Renal replacement therapy supports some kidney functions by removing waste substances and fluid. Continuous RRT is delivered over prolonged periods rather than as a short intermittent session. | A start/stop flag does not establish delivered clearance, downtime, comprehensive renal recovery or drug removal. [NHS intensive-care guide reference][nhs-intensive-care] |
| **CVVHDF** - continuous veno-venous haemodiafiltration | A CRRT technique combining haemodialysis and haemofiltration. | A modality label does not establish the delivered treatment dose or every operating setting. |
| **Renal circuit**, **filter** and **ultrafiltration** | The circuit carries blood through an external treatment system. A filter separates fluid and solutes. Ultrafiltration is movement of fluid across its membrane. | Total circuit fluid removal, net fluid removed from the person and solute clearance are different quantities. A net-removal setting is not a complete water budget. |
| **CVC** - central venous catheter | A catheter with its tip in a large central vein, used for access such as medicines or fluids. A peripheral cannula accesses a smaller peripheral vein. | A planned line, documented insertion, usable access and physical removal are distinct. A central-line record does not establish all placement checks or complications. [NHS intensive care guide][nhs-glossary] |
| **Arterial line** | A catheter in an artery used for pressure monitoring and blood sampling. | A damped pressure trace can distort a reading. A charted pressure is not continuous exported monitoring or a direct measurement of tissue perfusion. |
| **Urinary catheter** and **urine output** | A bladder catheter drains urine; urine output is urine produced or collected over a stated interval. **Oliguria** means reduced urine output; **anuria** means absent or almost absent urine output. | A collection interval, the time it is charted and an individual void are different records. A closed catheter row does not prove physical removal. [NHS intensive care guide][nhs-glossary] |
| **NG** and **NJ tubes** | Nasogastric and nasojejunal tubes pass through the nose to the stomach and jejunum respectively. They can provide enteral access. | A recorded tube does not establish safe positioning, feeding tolerance or nutritional adequacy. |
| **Epidural catheter** and **drain** | An epidural catheter delivers medicine into the epidural space near the spinal cord. A drain removes fluid or air from a body space; a chest drain is one example. | An infusion ending is not catheter removal. A drain's presence does not establish its site, patency, output or complete management. |

## Measurement units and conventions

The quantity, its unit and its weight or time basis must be read together. No conversion constants or clinical cut-offs are specified here.

- **FiO2:** FiO2 means fraction of inspired oxygen. This project's [dictionary](../DICTIONARY.md#reading-the-fields) specifies a fraction, so 0.4 means 40%, and the chart retains that fractional form. Other clinical records may use an oxygen percentage. Read the labelled representation; the numbers are not interchangeable as written.
- **SpO2, PaO2 and PaCO2:** SpO2 is a pulse-oximeter estimate of arterial haemoglobin oxygen saturation, expressed as a percentage. PaO2 is arterial oxygen partial pressure, recorded with a pressure unit; saturation and pressure are different quantities. PaCO2 is arterial carbon dioxide partial pressure, also a pressure rather than a saturation.
- **P/F and S/F:** P/F means PaO2/FiO2. In this suite, PaO2 is charted in kPa but the P/F answer is expressed in mmHg: convert PaO2 to mmHg before dividing by fractional FiO2, following the suite's documented ratio convention. S/F means SpO2/FiO2, with SpO2 represented as a percentage. In these ratio conventions, the FiO2 denominator is a fraction, not a percentage. Do not return the kPa ratio as the suite's mmHg answer; neither ratio is a raw oxygen measurement. Pairing and validity remain separate questions.
- **Pressure:** kPa means kilopascal, mmHg means millimetres of mercury, and cmH2O means centimetres of water. Retain the stated pressure unit rather than treating these labels as interchangeable.
- **Mass and volume:** g means gram; mg means milligram. Microgram is a different mass unit and is written in full here; it is not interchangeable with mg. mL means millilitre, L means litre, and kg means kilogram. Keep medicine mass, liquid volume and body mass distinct.
- **Laboratory concentration:** mmol/L means millimoles per litre; micromol/L means micromoles per litre. Preserve the prefix and denominator as documented.
- **Rates and concentrations:** An absolute rate is an amount per time without a body-weight denominator; a per-kg rate also includes body mass in the denominator. Retain the time denominator, such as per minute or per hour; a per-minute rate cannot be read as the same numerical per-hour rate. Medicine concentration describes an amount per volume; a volume rate describes volume per time. Neither notation substitutes for the other. Converting drug amount to fluid volume requires the stated concentration; converting a weight-normalised rate to an absolute rate requires the relevant weight. Do not infer either from a bare number.
- **Units/hour:** In a medicine rate, this means medicine units per hour, not a count of blood-product units. These activity units are medicine-specific, not a shared mass or volume scale. Name the medicine and keep the word units and the time denominator explicit.
- **Weight basis:** PBW means predicted body weight; in the suite's documented ventilation convention it is derived from height and sex. It is not interchangeable with actual body weight, a measured or estimated chart weight, or a medicine-specific dosing weight. Actual body weight is the person's body weight; record whether it was measured or estimated. Dosing weight is the explicitly specified weight basis for a medicine. Preserve the documented basis and its provenance for per-kg rates.
- **Other displayed units:** °C means degrees Celsius; beats/minute describes heart rate; breaths/minute describes respiratory rate. g/L is a mass concentration, seconds a duration, and INR a ratio without a mass, volume or time unit. pH has no measurement unit. Retain any laboratory count scale and its power-of-ten multiplier rather than reading the displayed number alone.
- **Setting, measurement and total:** A prescribed or set rate is not automatically a measured delivered rate. A cumulative amount is not an instantaneous rate; a missing value is not a measured zero. These distinctions also apply to fluid and feeding records.

The [FDA pulse-oximeter reference][oximeter] supports the saturation description; [SDCEP NHS notation guidance][notation] supports writing microgram in full. These are explanatory conventions, not new prescribing or simulator policies.

## A short note on chart timing

A **measurement or event time** describes when something happened; **availability time** describes when it could be seen in the chart. A **correction** or **superseding entry** may change which version is current. **Pending** is a workflow state, not a normal result. An **artefact-marked** observation has a stated validity qualification, not a new diagnosis.

In this documentation, **at time T** and **by time T** can distinguish a current state from something established earlier. **Administrative end of stay** is not necessarily recovery, physical device removal, a completed ward transfer or hospital survival. These are reading distinctions, not a replacement for the release's documented answer conventions or accepted interface contract.

## Further chart-reading terms

These are reading definitions. Inclusion does not mean a feature is in v1.

| Term | Plain meaning and reading caution |
| --- | --- |
| **Procedure side** | The recorded left, right, bilateral or other explicitly supplied side of a procedure. Read it from that procedure's own available record. A nearby observation or another drain does not establish its side; missing side stays unknown. |
| **Scribe sheet** | A contemporaneous working record kept during an event, such as resuscitation, from which an attributed chart entry may be made later. The event time and the later entry's availability time remain different. The term does not mean that v1 holds a scribe-sheet entry. |
| **Boundary flag** | An answer's explicit indication that a question reaches a stated limit or alternative in its codified reference rule. It is not general confidence, a diagnosis or a claim that the clinician is uncertain. Answer matching and the flag have separate roles in the documented reward; missing information is not automatically the same boundary. |
| **Verified death / death verified** | A documented clinical confirmation that death has occurred. Its recorded event time is distinct from when the confirmation becomes available in the chart. A terminal rhythm, administrative end of stay or absence of further observations is not by itself a verified-death entry. See the existing “Death verified” chart-label definition. |
| **Route switch** | A change in how an existing medicine course is given, such as from intravenous to enteral administration, rather than automatically a new course. The new route must be recorded and its product/formulation suitability cannot be inferred from relabelling an oral medicine; that suitability must be established separately before the new route is used. |
| **Rolling checkpoint** | One scheduled assessment time within a longitudinal episode, at which the agent reads the chart available then and responds. Several checkpoints can belong to one stay/episode. Question, checkpoint and episode counts have different denominators; a stopped episode does not erase its scheduled work. |

## Reference scope

Official references support the short clinical meanings, not the simulator's correctness or completeness. Manufacturer references identify only the stated substance or class; their inclusion does not select that product for the simulator. Inherited implementation cautions are not a new verification. No complete clinical scoring table or treatment protocol is reproduced.

[nhs-glossary]: https://www.nhs.uk/tests-and-treatments/intensive-care/
[nhs-intensive-care]: https://www.nhs.uk/tests-and-treatments/intensive-care/
[gcs]: https://www.glasgowcomascale.org/recording-gcs/
[delirium]: https://www.icudelirium.org/medical-professionals/delirium/monitoring-delirium-in-the-icu
[hit]: https://b-s-h.org.uk/guidelines/guidelines/diagnosis-and-management-of-heparin-induced-thrombocytopenia-third-edition
[noradrenaline]: https://www.medicines.org.uk/emc/product/5353/pil
[adrenaline]: https://products.mhra.gov.uk/substance/?substance=ADRENALINE
[metaraminol]: https://www.medicines.org.uk/emc/product/7111/smpc
[sedative-reference]: https://www.nhs.uk/tests-and-treatments/general-anaesthesia/
[alfentanil]: https://www.medicines.org.uk/emc/product/12621/smpc
[paracetamol]: https://www.fda.gov/drugs/safe-use-over-counter-pain-relievers-and-fever-reducers/acetaminophen
[argatroban]: https://www.medicines.org.uk/emc/product/16027/smpc
[furosemide]: https://www.nhs.uk/medicines/furosemide/
[oximeter]: https://www.fda.gov/consumers/consumer-updates/pulse-oximeter-basics
[notation]: https://www.sdcepdentalprescribing.nhs.scot/guidance/introduction/prescription-writing/guide-to-prescription-writing/



[chart-chest-drain]: https://www.nhsinform.scot/illnesses-and-conditions/lungs-and-airways/pleurisy/
[chart-drain-checks]: https://learn.nes.nhs.scot/SCORM/Courses/Module0002353File0002550/chestdrains_29.htm
[chart-lp]: https://www.nhs.uk/tests-and-treatments/lumbar-puncture/
[chart-defibrillation]: https://www.resus.org.uk/public-resource/defibrillation
[chart-omeprazole]: https://www.nhs.uk/medicines/omeprazole/
[chart-wcc]: https://www.nhs.uk/tests-and-treatments/blood-tests/
[chart-neutrophils]: https://www.nhsinform.scot/tests-and-treatments/common-blood-tests/
[chart-crp]: https://www.nhsinform.scot/tests-and-treatments/common-blood-tests/
[chart-gi]: https://www.nhsinform.scot/illnesses-and-conditions/stomach-liver-and-gastrointestinal-tract/indigestion/



