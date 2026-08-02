Created a notebook (notebooks/01_explore_pan12.ipynb) and inspected:

How many conversations
How labels are structured
Message format
Average length
Class imbalance

Extraction complete!

XML exists          : True
Predators TXT exists: True

=== Ground Truth Labels ===
Total labeled predators: 142
Sample predator IDs: ['ab9d9cb1746f4aa471cb7c648d6cbefa', '0526eb9cfcee11c0036f3fa6d11158d5', '902cddc2765a0700c9d1d543c9a4d52f', 'e788b3a47e4d812ed26036a93272c134', '3cf9477a8025ec6420d1e195e2b76324']

Parsing XML corpus (this may take a few seconds)...

=== Sample Message Structure ===
                            conv_id                            author   time  \
0  e621da5de598c9321a1d505ea95e6a2d  97964e7a9e8eb9cf78f2e4d7b2ff34c7  03:20   
1  e621da5de598c9321a1d505ea95e6a2d  0158d0d6781fc4d493f243d4caa49747  03:20   
2  e621da5de598c9321a1d505ea95e6a2d  0158d0d6781fc4d493f243d4caa49747  03:20   

        text  is_predator  
0      Hola.        False  
1        hi.        False  
2  whats up?        False  

================ DATASET SUMMARY ================
Total Conversations  : 66,927
Total Messages       : 903,607
Total Unique Authors : 97,689
=================================================

=== Conversation Lengths (Messages) ===
Average Messages per Conv : 13.50
Median Messages per Conv  : 4.00
Max Messages in a Conv    : 1166

=== Message Lengths (Words) ===
Average Words per Message : 6.22
Median Words per Message  : 3.00

=== CLASS IMBALANCE METRICS ===
Predator Authors  : 142 / 97,689 (0.15%)
Predatory Convs   : 2,016 / 66,927 (3.01%)
Predator Messages : 40,978 / 903,607 (4.53%)



