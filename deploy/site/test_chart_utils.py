import unittest
from decimal import Decimal
from chart_utils import build_chart, nice_ticks

class ChartTests(unittest.TestCase):
    def test_ticks(self):
        self.assertEqual(nice_ticks([847000]), [0,200000,400000,600000,800000,1000000])
        self.assertEqual(nice_ticks([0],integer=True), [0,1])
        t=nice_ticks([-2,5],symmetric=True)
        self.assertEqual(t[0],-t[-1])
    def test_combo_alignment(self):
        c=build_chart(('Month','Treatments','Completion (%)'),[(202401,Decimal('12'),80),(202402,20,100)],'combo')
        for bar,dot in zip(c['rects'],c['dots']):
            self.assertAlmostEqual(bar['x']+bar['w']/2,dot['x'])
        self.assertEqual(c['dots'][-1]['y'],16)
    def test_missing_and_negative(self):
        c=build_chart(('Month','Total billed revenue','Payment revenue'),[(202401,-5,None),(202402,0,20)],'lines')
        self.assertEqual(len(c['dots']),3)
        self.assertTrue(all(16<=d['y']<=218 for d in c['dots']))
    def test_horizontal(self):
        for kind,cols,rows in [('bar',('Vendor','Outflow'),[('Long vendor name'*4,20)]),('stack',('Age','Status','Treatments'),[('Adult','Completed',10),('Adult','Failed',5)]),('diverging',('Type','Status','Completion rate vs. average'),[('Type','Completed',-2),('Type','Failed',3)])]:
            c=build_chart(cols,rows,kind)
            self.assertTrue(all(r['w']>=0 and r['x']>=190-1e-8 and r['x']+r['w']<=620+1e-8 for r in c['rects']))
